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
