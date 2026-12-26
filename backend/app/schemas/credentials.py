"""Credential health and sync-job API shapes (P1-20 / SYNC-1). No token, secret, ciphertext or provider payload."""

from __future__ import annotations

from datetime import datetime

from .base import ApiModel


class CredentialHealthOut(ApiModel):
    # unknown (not checked yet) | valid | expiring | invalid | insufficient_permissions | unavailable (check failed, retried)
    status: str
    checked_at: datetime | None  # last check that got an answer from Meta
    attempted_at: datetime | None
    expires_at: datetime | None  # null = Meta reported no expiry (or not checked yet): never shown as expired
    data_access_expires_at: datetime | None
    missing_scopes: list[str]
    error_code: str | None
    method: str | None  # debug_token | probe | stored
    next_check_at: datetime | None


class SyncJobOut(ApiModel):
    id: str
    status: str  # queued | running | retrying | succeeded | failed | cancelled | stale
    trigger: str
    queued_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    retry_count: int
    max_retries: int
    next_retry_at: datetime | None
    error_category: str | None
    error_message: str | None


class PageSyncOut(ApiModel):
    active: SyncJobOut | None = None  # queued / running / retrying: never "completed"
    last: SyncJobOut | None = None  # the last finished job


class RevocationPlanOut(ApiModel):
    generation: int | None
    connection_kind: str
    connection_id: str
    label: str
    contract: str  # facebook_user_permissions | business_integration | instagram_login | unknown_identity
    automated: bool  # NADIA has a documented way to ask Meta (not live verified)
    can_revoke: bool  # ... and would send it now if asked
    decision: str
    reason: str | None
    manual_steps: str
    shared_in_workspace: int  # other connections of this workspace using the same grant (other workspaces never counted here)
    shared: bool
    scope: str
    verification: str


class AdsOperationRefOut(ApiModel):
    id: str
    operation: str
    state: str
    draft_id: str | None
    provider_ids: dict


class DisconnectAdsImpactOut(ApiModel):
    open_operations: list[AdsOperationRefOut]
    running_ads: int
    running_daily_budget: float
    ads_may_continue: bool


class DisconnectPreviewOut(ApiModel):
    revocation: RevocationPlanOut
    ads: DisconnectAdsImpactOut


class RevocationOut(ApiModel):
    id: str
    connection_kind: str
    connection_id: str
    label: str
    contract: str
    # pending | in_progress | unknown | confirmed | failed | not_sent | not_supported | skipped_shared |
    # skipped_unverified | local_only | manually_resolved
    state: str
    reason: str | None
    requested: bool
    manual_steps: str
    manual_required: bool
    evidence_kind: str | None  # provider (Meta answered) | human (a person recorded it) | null
    attempts: int
    error_class: str | None
    error_message: str | None
    can_check: bool
    can_retry: bool
    can_record: bool
    resolution: dict | None
    evidence: list[dict]
    created_at: str | None
    attempt_started_at: str | None
    attempt_finished_at: str | None


class RevocationRetryIn(ApiModel):
    confirm: bool = False


class RevocationResolveIn(ApiModel):
    confirm: bool = False
    statement: str = ""
