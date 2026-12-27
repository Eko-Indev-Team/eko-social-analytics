"""Privacy administration request bodies (P0-5, P0-6). Responses are plain dicts of counts, codes and dates."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field

from .base import ApiModel


class _In(ApiModel):
    model_config = ConfigDict(extra="forbid")


class PolicyIn(_In):
    action: Literal["retain", "delete", "anonymise"]
    # Strict int: "30", 30.5, true are rejected by validation (no silent coercion of a destructive value).
    retain_days: int | None = Field(default=None, strict=True)
    approval_reference: str | None = Field(default=None, max_length=200)
    confirm: str | None = Field(default=None, max_length=60)
    expected_version: int | None = None


class PurgeRunIn(_In):
    data_class: str = Field(max_length=40)
    digest: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    cutoff: str = Field(max_length=40)
    confirm: str = Field(max_length=60)


class HoldIn(_In):
    data_class: str | None = Field(default=None, max_length=40)
    reason: Literal["litigation", "regulatory", "investigation", "customer_dispute", "other"]
    note: str | None = Field(default=None, max_length=500)


class HoldReleaseIn(_In):
    confirm: str = Field(max_length=40)
    note: str = Field(max_length=500)
