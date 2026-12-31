"""Ads module (port of the AdMarketer Flask app): Meta paid ads, lead-form leads, creatives, website signups,
reference datasets, sync runs and Ad Studio drafts.

Every table is workspace-owned (the tenant filter in ``app.core.tenancy`` applies) and holds data for exactly one
workspace — the one that owns the Meta / Eko credentials configured in ``backend/.env``. Provider identifiers
(Meta ``ad_id``, ``campaign_id``, lead ids, signup ids) are unique *per workspace*, never globally.

PII lives only in ``ads_leads`` (answers, name, phone) and ``ads_website_signups`` (mobile, name, shop address);
the API masks those columns for roles without the ``ads:leads`` permission.

The report builders never read these models directly — they use the dict shapes returned by
``app.services.ads.records`` (identical to AdMarketer's in-memory records).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint,
    func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, WorkspaceOwned

AD_CHANNELS = ("lead_form", "website", "other")
SYNC_KINDS = ("meta", "signups")
SYNC_STATUSES = ("queued", "running", "succeeded", "failed")
ACTIVE_SYNC_STATUSES = ("queued", "running")
QUALIFICATION_STATUSES = ("sbi_strong", "esaf_strong", "esaf_pitch", "needs_info", "not_qualified")
PLATFORMS = ("facebook", "instagram", "both")
LEAD_PLATFORMS = ("facebook", "instagram")
QUALIFICATION_CHECK = "qualification_status IN ('sbi_strong', 'esaf_strong', 'esaf_pitch', 'needs_info', 'not_qualified')"
# Follow-up status of an ad lead: the same vocabulary as Instagram leads (``app.models.enums.LeadStatus``).
LEAD_WORKFLOW_STATUSES = ("new", "contacted", "qualified", "converted", "lost")
LEAD_STATUS_CHECK = "status IN ('new', 'contacted', 'qualified', 'converted', 'lost')"


class AdsMetaAd(WorkspaceOwned, TimestampMixin, Base):
    """One Meta ad (AdMarketer practice: one campaign = one ad). Rows are upserted by a successful pull and are
    never deleted by a failed or empty one. Metric/creative/breakdown/targeting payloads keep AdMarketer's
    ad-record field names so ``records.load_ad_records`` can rebuild the exact record dict."""

    __tablename__ = "ads_meta_ads"
    __table_args__ = (
        UniqueConstraint("workspace_id", "ad_id"),
        CheckConstraint("channel IN ('lead_form', 'website', 'other')", name="channel_values"),
        Index("ix_ads_meta_ads_workspace_campaign", "workspace_id", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ad_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str | None] = mapped_column(String(64))
    account_name: Mapped[str | None] = mapped_column(String(300))
    campaign_id: Mapped[str] = mapped_column(String(64))
    campaign_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(64))
    objective: Mapped[str | None] = mapped_column(String(64))
    channel: Mapped[str] = mapped_column(String(16), server_default="other")
    # Meta's own ISO strings (e.g. "2026-08-27T12:01:02+0530"), kept verbatim: the report builders slice them.
    created_time: Mapped[str | None] = mapped_column(String(40))
    first_impression_date: Mapped[str | None] = mapped_column(String(10))
    first_impression_hour: Mapped[str | None] = mapped_column(String(16))
    ad_name: Mapped[str | None] = mapped_column(Text)
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    creative: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    metrics: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    breakdowns: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # AdMarketer's ``targeting_summary`` with ``targeted_pincodes`` stored as a sorted list.
    targeting: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    lead_form_id: Mapped[str | None] = mapped_column(String(64))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdsTargetingRecord(WorkspaceOwned, TimestampMixin, Base):
    """Durable per-campaign targeting (port of ``ad_targeted_pincodes.json``). The only record of what old ads
    targeted: the sync upserts it only from a *successful* targeting fetch and never deletes it."""

    __tablename__ = "ads_targeting_records"
    __table_args__ = (UniqueConstraint("workspace_id", "campaign_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    campaign_id: Mapped[str] = mapped_column(String(64))
    campaign_name: Mapped[str | None] = mapped_column(Text)
    ad_name: Mapped[str | None] = mapped_column(Text)
    account_name: Mapped[str | None] = mapped_column(String(300))
    pincodes: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    locations: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    interests_behaviors: Mapped[str] = mapped_column(Text, server_default="")
    setup: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class AdsLead(WorkspaceOwned, TimestampMixin, Base):
    """A lead-form submission (**PII**: answers, name, phone). ``ad_id`` is the ad the lead was *assigned* to by
    the shared-form reconstruction (NULL = fetched from a shared form but not attributed to any ad)."""

    __tablename__ = "ads_leads"
    __table_args__ = (
        UniqueConstraint("workspace_id", "meta_lead_id"),
        Index("ix_ads_leads_workspace_ad", "workspace_id", "ad_id"),
        CheckConstraint("esaf_response IS NULL OR esaf_response IN ('yes', 'no')", name="esaf_values"),
        CheckConstraint("esaf_response_source IS NULL OR esaf_response_source IN ('form', 'staff')", name="esaf_source_values"),
        CheckConstraint(QUALIFICATION_CHECK, name="qualification_values"),
        CheckConstraint("platform IS NULL OR platform IN ('facebook', 'instagram')", name="platform_values"),
        CheckConstraint(LEAD_STATUS_CHECK, name="status_values"),
        CheckConstraint("campaign_attribution IS NULL OR campaign_attribution IN ('lead', 'ad')", name="campaign_attribution_values"),
        CheckConstraint("(meta_campaign_id IS NULL) = (campaign_attribution IS NULL)", name="campaign_attribution_present"),
        CheckConstraint("workflow_version >= 0", name="workflow_version_range"),
        Index("ix_ads_leads_workspace_status", "workspace_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    meta_lead_id: Mapped[str] = mapped_column(String(64))
    ad_id: Mapped[str | None] = mapped_column(String(64))
    form_id: Mapped[str | None] = mapped_column(String(64))
    created_time: Mapped[str | None] = mapped_column(String(40))
    # {question label: answer text} exactly as AdMarketer builds it (labels from the form's questions).
    answers: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(64))
    submitted_pincode: Mapped[str | None] = mapped_column(String(6))
    pincode_qualified: Mapped[bool | None] = mapped_column(Boolean)
    # = can_invest AND education_ok (qualification rules of 2026-11-18); ``qualified`` = status sbi_strong / esaf_strong.
    passes_screening: Mapped[bool] = mapped_column(Boolean, server_default="false")
    qualified: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # Qualification inputs (True / False / NULL = unknown) and outcome — see app.services.qualification.
    pincode_match: Mapped[bool | None] = mapped_column(Boolean)
    education_answer: Mapped[str | None] = mapped_column(Text)
    education_level: Mapped[str | None] = mapped_column(String(32))
    education_ok: Mapped[bool | None] = mapped_column(Boolean)
    can_invest: Mapped[bool | None] = mapped_column(Boolean)
    esaf_response: Mapped[str | None] = mapped_column(String(3))
    # "form" (lead-form answer) or "staff" (set after a call; wins over the form and survives syncs).
    esaf_response_source: Mapped[str | None] = mapped_column(String(8))
    qualification_status: Mapped[str] = mapped_column(String(16), server_default="needs_info", index=True)
    # Where the lead form was filled in, from Meta's lead ``platform`` field (fb → facebook, ig → instagram); NULL = not said.
    platform: Mapped[str | None] = mapped_column(String(16))

    # --- Follow-up workflow (P1-17). Set by staff only; Meta syncs and webhooks never write these columns.
    # Same vocabulary as Instagram leads (``LeadStatus``).
    status: Mapped[str] = mapped_column(String(16), server_default="new")
    notes: Mapped[str | None] = mapped_column(Text)  # PII (free text about a person): anonymised to NULL
    # The workspace member following the lead up (same workspace and active when assigned; checked in the service).
    assignee_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"), index=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Bumped by every staff change; a PATCH may send the version it read and gets 409 when someone changed it meanwhile.
    workflow_version: Mapped[int] = mapped_column(Integer, server_default="0")

    # --- Attribution (P1-17). Meta provider ids (never NADIA ids). NULL = unknown; a later read never blanks a value.
    # ``campaign_attribution``: "lead" = Meta's lead object named the campaign; "ad" = taken from the stored ad the lead
    # is assigned to (``ads_meta_ads.campaign_id``, same workspace). The ad set comes only from Meta's lead object.
    meta_campaign_id: Mapped[str | None] = mapped_column(String(64))
    meta_adset_id: Mapped[str | None] = mapped_column(String(64))
    campaign_attribution: Mapped[str | None] = mapped_column(String(8))
    # ADS-LEADS-CAP: the ad Meta's own lead object names (verified ad-level attribution). Never inferred.
    meta_ad_id: Mapped[str | None] = mapped_column(String(64))


class AdsCreative(WorkspaceOwned, TimestampMixin, Base):
    """Caption text and picture metadata each ad ran with (port of ``ad_creatives.json``). Text is never blanked
    by a thinner later read."""

    __tablename__ = "ads_creatives"
    __table_args__ = (UniqueConstraint("workspace_id", "ad_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ad_id: Mapped[str] = mapped_column(String(64))
    campaign_id: Mapped[str | None] = mapped_column(String(64))
    account_name: Mapped[str | None] = mapped_column(String(300))
    built: Mapped[str | None] = mapped_column(String(10))
    type: Mapped[str] = mapped_column(String(16), server_default="unknown")
    primary_text: Mapped[str] = mapped_column(Text, server_default="")
    headline: Mapped[str] = mapped_column(Text, server_default="")
    description: Mapped[str] = mapped_column(Text, server_default="")
    cta: Mapped[str] = mapped_column(String(64), server_default="")
    image_hash: Mapped[str] = mapped_column(String(128), server_default="")
    image_full: Mapped[bool] = mapped_column(Boolean, server_default="false")


class AdsCreativeImage(WorkspaceOwned, TimestampMixin, Base):
    """The ad's picture, downloaded because Meta's image links expire within days."""

    __tablename__ = "ads_creative_images"
    __table_args__ = (UniqueConstraint("workspace_id", "ad_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ad_id: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(32))
    byte_size: Mapped[int] = mapped_column(Integer)
    is_full: Mapped[bool] = mapped_column(Boolean, server_default="false")
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class AdsCreativeLabel(WorkspaceOwned, TimestampMixin, Base):
    """Hand label of a picture (``creative_labels.json``): image_hash → image_type."""

    __tablename__ = "ads_creative_labels"
    __table_args__ = (UniqueConstraint("workspace_id", "image_hash"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    image_hash: Mapped[str] = mapped_column(String(128))
    image_type: Mapped[str] = mapped_column(Text)


class AdsOptimization(WorkspaceOwned, TimestampMixin, Base):
    """What each campaign's ad set optimises for (``ad_optimization.json``; the sync also fills it)."""

    __tablename__ = "ads_optimization"
    __table_args__ = (UniqueConstraint("workspace_id", "campaign_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    campaign_id: Mapped[str] = mapped_column(String(64))
    optimization_goal: Mapped[str | None] = mapped_column(String(64))
    bid_strategy: Mapped[str | None] = mapped_column(String(64))
    pixel_id: Mapped[str | None] = mapped_column(String(64))
    custom_event_type: Mapped[str | None] = mapped_column(String(64))
    # Meta returns budgets as strings in the account currency's minor unit; kept verbatim.
    daily_budget: Mapped[str | None] = mapped_column(String(32))
    lifetime_budget: Mapped[str | None] = mapped_column(String(32))


class AdsWebsiteSignup(WorkspaceOwned, TimestampMixin, Base):
    """A signup from the Eko signup admin API, matched to an ad (**PII**: mobile, name, shop address)."""

    __tablename__ = "ads_website_signups"
    __table_args__ = (
        UniqueConstraint("workspace_id", "signup_id"),
        CheckConstraint("attribution_tier IN ('campaign_matched', 'fbclid_only', 'none')", name="tier_values"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    signup_id: Mapped[str] = mapped_column(String(64))
    mobile: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[str | None] = mapped_column(String(40))
    qualification_verdict: Mapped[str | None] = mapped_column(String(64))
    shop_address: Mapped[str | None] = mapped_column(Text)
    attribution_tier: Mapped[str] = mapped_column(String(32), server_default="none")
    matched_campaign_id: Mapped[str | None] = mapped_column(String(64))
    matched_campaign_name: Mapped[str | None] = mapped_column(Text)
    utm_source: Mapped[str] = mapped_column(Text, server_default="")
    utm_medium: Mapped[str] = mapped_column(Text, server_default="")
    utm_campaign: Mapped[str] = mapped_column(Text, server_default="")
    # Any further keys the signup fetcher returns (kept so the dict round-trips unchanged).
    extra: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))


class AdsReferenceDataset(WorkspaceOwned, TimestampMixin, Base):
    """Read-only reference data used by Ad Studio targeting (CSP / village / district locations). Not PII."""

    __tablename__ = "ads_reference_datasets"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))
    source_file: Mapped[str | None] = mapped_column(String(200))
    row_count: Mapped[int] = mapped_column(Integer, server_default="0")
    data: Mapped[Any] = mapped_column(JSONB, deferred=True)


class AdsSyncRun(WorkspaceOwned, Base):
    """One Meta or signup sync (job + history). At most one queued/running run per workspace and kind (partial
    unique index), so repeated clicks and scheduler ticks cannot pile up. Error fields hold our own safe codes
    and redacted messages, never tokens or provider payloads."""

    __tablename__ = "ads_sync_runs"
    __table_args__ = (
        Index("uq_ads_sync_runs_one_active", "workspace_id", "kind", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_ads_sync_runs_workspace_kind_queued", "workspace_id", "kind", "queued_at"),
        CheckConstraint("kind IN ('meta', 'signups')", name="kind_values"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status_values"),
        CheckConstraint("trigger IN ('manual', 'scheduled', 'import')", name="trigger_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    triggered_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # X-5: the Facebook business credential generation the run was queued with (NULL = server-level legacy credential).
    credential_generation: Mapped[int | None] = mapped_column(Integer)
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)


class AdsStudioDraft(WorkspaceOwned, TimestampMixin, Base):
    """An Ad Studio run: the brief, generated copy, targeting, guardrails, picture and the payload that would be
    (dry run) or was (live) sent to Meta, with the resulting Meta ids."""

    __tablename__ = "ads_studio_drafts"
    __table_args__ = (
        CheckConstraint("mode IN ('dry_run', 'live')", name="mode_values"),
        # unresolved: Meta did not confirm a write (timeout / dropped connection after sending); never resent automatically.
        CheckConstraint("status IN ('draft', 'built', 'active', 'failed', 'unresolved')", name="status_values"),
        CheckConstraint("platform IN ('facebook', 'instagram', 'both')", name="platform_values"),
        Index("ix_ads_studio_drafts_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Where the ad runs: 'facebook' | 'instagram' | 'both' (Meta publisher_platforms).
    platform: Mapped[str] = mapped_column(String(16), server_default="both")
    # The NADIA campaign this ad belongs to (unified campaign flow), if any.
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("campaigns.id", ondelete="SET NULL"), index=True)
    brief: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    copy: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    targeting: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    guardrails: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    image_content_type: Mapped[str | None] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # Anything else a run produces (insights snapshot, optimizer actions, …).
    result: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    mode: Mapped[str] = mapped_column(String(16), server_default="dry_run")
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    meta_ids: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # P1-24: the ad account chosen for this draft among the workspace's selected ones (None = the workspace default).
    ad_account_id: Mapped[str | None] = mapped_column(String(64))
    created_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)


class AdsStudioAdImage(WorkspaceOwned, TimestampMixin, Base):
    """The picture of one extra ad of a multi-ad draft (ads 2–4 share the draft's ad set and budget). Ad 1's picture stays
    on ``ads_studio_drafts.image``; an extra ad without its own picture uses ad 1's."""

    __tablename__ = "ads_studio_ad_images"
    __table_args__ = (
        UniqueConstraint("draft_id", "position"),
        CheckConstraint("position BETWEEN 2 AND 4", name="position_values"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("ads_studio_drafts.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    image: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    image_content_type: Mapped[str] = mapped_column(String(32))


class AdsStudioMedia(WorkspaceOwned, TimestampMixin, Base):
    """One video or picture of a video / carousel ad in a draft: ``slot`` is ``video``, ``thumbnail`` (the video's cover),
    ``card-<key>`` (a carousel card's picture) or ``card-<key>-video`` (a card's optional video, Facebook only). The bytes
    live in ``ads_studio_media_chunks`` (written in ~8 MB parts), so a video never travels as one huge value; both rows go
    with the draft (and the workspace) on delete. ``sha256`` is set when the upload completes."""

    __tablename__ = "ads_studio_media"
    __table_args__ = (
        UniqueConstraint("draft_id", "position", "slot"),
        CheckConstraint("position BETWEEN 1 AND 4", name="position_values"),
        CheckConstraint("kind IN ('image', 'video')", name="kind_values"),
        CheckConstraint("status IN ('uploading', 'ready')", name="status_values"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    draft_id: Mapped[str] = mapped_column(ForeignKey("ads_studio_drafts.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    slot: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(8))
    content_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    received_bytes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    status: Mapped[str] = mapped_column(String(16), server_default="uploading")
    sha256: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class AdsStudioMediaChunk(WorkspaceOwned, Base):
    """The bytes of one :class:`AdsStudioMedia`, in order (``seq`` 0, 1, 2 …)."""

    __tablename__ = "ads_studio_media_chunks"

    media_id: Mapped[str] = mapped_column(ForeignKey("ads_studio_media.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


# ------------------------------------------------------------------------------------- operation journal (P0-2 / ADS-R)
# pending: recorded (durably, before anything is sent); may be sent at any moment.
# in_progress: being sent in the current transaction (never observed durably on its own: a worker that dies leaves
#              the row ``pending`` and the lease reaper turns it into ``unknown``, never back into a retry).
# confirmed: Meta confirmed the outcome (an answer, or a read-back / lookup with enough evidence).
# rejected: definitely not applied (Meta refused, or it was never sent); ``error_class`` says which.
# unknown: sent but never confirmed (timeout, dropped connection, 5xx, interrupted worker): never resent.
# reconciliation_required: automatic reconciliation could not decide; a person must check Ads Manager.
# manually_resolved: an Owner/Admin recorded what they verified (human evidence, not a Meta confirmation).
ADS_OPERATION_STATES = ("pending", "in_progress", "confirmed", "rejected", "unknown", "reconciliation_required", "manually_resolved")
ADS_OPERATION_OPEN_STATES = ("pending", "in_progress", "unknown", "reconciliation_required")
ADS_OPERATION_UNRESOLVED_STATES = ("unknown", "reconciliation_required")
ADS_OPERATIONS = ("publish", "activate", "pause", "resume", "budget", "rename", "edit", "copy")


class AdsOperation(WorkspaceOwned, TimestampMixin, Base):
    """One advertising mutation NADIA attempted at Meta, recorded before it is sent (durable journal)."""

    __tablename__ = "ads_operations"
    __table_args__ = (
        CheckConstraint("state IN ('pending', 'in_progress', 'confirmed', 'rejected', 'unknown', 'reconciliation_required', "
                        "'manually_resolved')", name="state_values"),
        CheckConstraint("operation IN ('publish', 'activate', 'pause', 'resume', 'budget', 'rename', 'edit', 'copy')",
                        name="operation_values"),
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_ads_operations_idempotency_key"),
        # At most one open operation per target (a draft's object tree, or one synced Meta ad / campaign): repeated
        # clicks, concurrent requests, duplicate worker deliveries and anything while an outcome is unknown are refused.
        Index("uq_ads_operations_one_open_per_target", "workspace_id", "target_key", unique=True,
              postgresql_where=text("state IN ('pending', 'in_progress', 'unknown', 'reconciliation_required')")),
        Index("ix_ads_operations_workspace_state", "workspace_id", "state"),
        Index("ix_ads_operations_due", "state", "next_reconcile_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    draft_id: Mapped[str | None] = mapped_column(ForeignKey("ads_studio_drafts.id", ondelete="SET NULL"), index=True)
    target_key: Mapped[str] = mapped_column(String(120))
    operation: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(32), server_default="pending")
    # Who asked: a member ("member"), an agent ("agent:<key>", with its action id) or the system.
    initiated_by: Mapped[str] = mapped_column(String(64), server_default="member")
    initiated_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    agent_action_id: Mapped[str | None] = mapped_column(String(64))
    # The credential the operation was authorized with (kind + generation): a reconnected workspace never receives a
    # stale operation's results, and a stale operation is never sent with the new credential.
    credential_kind: Mapped[str | None] = mapped_column(String(32))
    credential_generation: Mapped[int | None] = mapped_column(Integer)
    ad_account_id: Mapped[str | None] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_fingerprint: Mapped[str] = mapped_column(String(64))
    # Safe request parameters (target status, budget, name, object ids). Never a token or personal data.
    request: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # Short reference embedded in the names of created objects (publish), so a lookup can find them.
    provider_ref: Mapped[str | None] = mapped_column(String(32))
    provider_ids: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # Per-object status read back from Meta: {"campaign": {"id", "status", "effective_status", "read_at"}, …}
    provider_state: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    attempt_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_class: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(400))
    # Evidence entries [{at, source, result, detail}] — appended, never rewritten.
    reconciliation: Mapped[list[Any]] = mapped_column(server_default=text("'[]'::jsonb"))
    reconcile_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_reconcile_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resolved_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    audit_request_id: Mapped[str | None] = mapped_column(String(64))


class AdsSpendingPolicy(WorkspaceOwned, Base):
    """D-11: the workspace's own advertising spending limit. No amount is invented: unset ⇒ nothing can start spending."""

    __tablename__ = "ads_spending_policies"
    __table_args__ = (
        UniqueConstraint("workspace_id", name="uq_ads_spending_policies_workspace"),
        CheckConstraint("max_daily_budget IS NULL OR max_daily_budget > 0", name="max_daily_budget_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    max_daily_budget: Mapped[float | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), server_default="INR")
    note: Mapped[str | None] = mapped_column(String(300))
    updated_by_member_id: Mapped[str | None] = mapped_column(ForeignKey("team_members.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------------------------------------------- ADS-DATA-1
AD_LEVELS = ("account", "campaign", "adset", "ad")
LEVEL_CHECK = "level IN ('account', 'campaign', 'adset', 'ad')"


class AdsEntity(WorkspaceOwned, TimestampMixin, Base):
    """ADS-DATA-1: every campaign, ad set and ad of a synced ad account (all pages, not just the first ad). Rows are
    upserted by a successful hierarchy read and never deleted; an object Meta stops listing keeps ``last_seen_at``."""

    __tablename__ = "ads_entities"
    __table_args__ = (
        UniqueConstraint("workspace_id", "level", "meta_id"),
        CheckConstraint("level IN ('campaign', 'adset', 'ad')", name="entity_level_values"),
        Index("ix_ads_entities_parent", "workspace_id", "account_id", "level", "campaign_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    level: Mapped[str] = mapped_column(String(8))
    meta_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    campaign_id: Mapped[str | None] = mapped_column(String(64))
    adset_id: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(32))
    effective_status: Mapped[str | None] = mapped_column(String(48))
    objective: Mapped[str | None] = mapped_column(String(64))
    # Meta's own fields kept verbatim (budgets in the account's minor unit, optimisation goal, created/stop time).
    details: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdsInsightDaily(WorkspaceOwned, Base):
    """ADS-DATA-1: one day of Meta insights for one account, campaign, ad set or ad (``time_increment=1``). A re-read
    of a day replaces it. Additive metrics sum over any range; ``reach`` and ``frequency`` are per day only (Meta
    counts unique people per period, so daily reach must never be summed into a range)."""

    __tablename__ = "ads_insights_daily"
    __table_args__ = (
        UniqueConstraint("workspace_id", "level", "meta_id", "day"),
        CheckConstraint(LEVEL_CHECK, name="insight_level_values"),
        Index("ix_ads_insights_daily_account_day", "workspace_id", "account_id", "level", "day"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    level: Mapped[str] = mapped_column(String(8))
    meta_id: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[str] = mapped_column(String(64))
    campaign_id: Mapped[str | None] = mapped_column(String(64))
    adset_id: Mapped[str | None] = mapped_column(String(64))
    day: Mapped[date] = mapped_column(Date)
    impressions: Mapped[int] = mapped_column(BigInteger, server_default="0")
    clicks: Mapped[int] = mapped_column(BigInteger, server_default="0")
    link_clicks: Mapped[int] = mapped_column(BigInteger, server_default="0")
    leads: Mapped[int] = mapped_column(BigInteger, server_default="0")
    spend: Mapped[Any] = mapped_column(Numeric(14, 2), server_default="0")
    reach: Mapped[int | None] = mapped_column(BigInteger)
    actions: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdsDataSyncState(WorkspaceOwned, Base):
    """ADS-DATA-1: progress and health of the hierarchy and daily-insights sync of one ad account. ``state`` is
    ``complete``, ``partial`` (some page or level could not be read), ``failed`` or ``never``; readers derive ``stale``
    from ``completed_at``. ``insights_through`` lets a long backfill resume across runs."""

    __tablename__ = "ads_data_sync_states"
    __table_args__ = (
        UniqueConstraint("workspace_id", "account_id"),
        CheckConstraint("state IN ('never', 'complete', 'partial', 'failed')", name="data_state_values"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str | None] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(16), server_default="never")
    # Oldest day the backfill must reach, and the day through which every level has been read.
    backfill_since: Mapped[date | None] = mapped_column(Date)
    insights_from: Mapped[date | None] = mapped_column(Date)
    insights_through: Mapped[date | None] = mapped_column(Date)
    counts: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    # Problems of the last run: [{"level": ..., "stage": "entities"|"insights", "error": "<redacted class/code>"}].
    problems: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
