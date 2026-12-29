"""P1-13: copying a published Ad Studio campaign on Meta (``POST /{campaign_id}/copies``), journalled (P0-2).

Documented Meta contract (Marketing API, campaign copies edge):
- parameters ``deep_copy`` (default false: the campaign only) and ``status_option`` (ACTIVE | PAUSED |
  INHERITED_FROM_SOURCE, default PAUSED); NADIA always sends ``deep_copy=true`` and ``status_option=PAUSED`` explicitly;
- the answer is ``{copied_campaign_id, ad_object_ids: [{ad_object_type, source_id, copied_id}]}``;
- a synchronous copy may include at most 3 child ads (an Ad Studio campaign has exactly one).

Assumptions that need live verification (Kind M), handled fail-closed:
- the ``ad_object_type`` spellings for the ad set and creative (``ad_set`` / ``unique_adcreative`` as documented); an
  answer without the copied ad set and ad ids is treated as unconfirmed (never resent; a person checks Ads Manager);
- that the copies arrive PAUSED: NADIA reads each copied object's status back and shows what Meta reports;
- no documented read lists a campaign's copies, so an unconfirmed copy is reconciled by a person, not automatically.

Not sent: ``rename_options`` (its field names were not established), time overrides, ``parameter_overrides``.
"""

from __future__ import annotations

import copy as _copy
import secrets
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ConflictError
from app.models import AdsStudioDraft, Campaign
from app.models.enums import CampaignStatus
from app.services.common import utcnow

from . import operations, write_policy
from .studio.meta import MetaPublishError

COPY_BODY = {"deep_copy": True, "status_option": "PAUSED"}
SYNC_AD_LIMIT = 3
CLOSED = ("ARCHIVED", "DELETED")
TYPE_KEYS = {"campaign": "campaign_id", "ad_set": "ad_set_id", "ad": "ad_id", "unique_adcreative": "creative_id"}


class CopyNotAllowed(ConflictError):
    code = "copy_not_allowed"


def copy_blocker(db: Session, draft: AdsStudioDraft) -> str | None:
    ids = draft.meta_ids or {}
    if ((draft.brief or {}).get("target") or {}).get("mode") == "existing_ad_set":
        return "existing_ad_set"  # its campaign was not created by NADIA's draft: never deep-copied from here
    if draft.mode != "live" or not all(ids.get(k) for k in ("campaign_id", "ad_set_id", "ad_id")):
        return "not_published"
    if draft.status not in ("built", "active"):
        return "draft_state"
    if write_policy.classify(db, draft=draft) != "nadia":
        return "external"
    objects = ((draft.result or {}).get("provider_state") or {}).get("objects") or {}
    if any((objects.get(k) or {}).get("status") in CLOSED for k in ("campaign", "ad_set", "ad")):
        return "archived"  # Meta does not document copying archived or deleted objects
    return None


def parse_copy(answer: dict, source_ids: dict) -> dict[str, str]:
    """The copied ids, keyed like ``meta_ids``. Only ids Meta named for one of the draft's own source objects count."""
    out: dict[str, str] = {}
    if answer.get("copied_campaign_id"):
        out["campaign_id"] = str(answer["copied_campaign_id"])
    sources = {str(v): k for k, v in (source_ids or {}).items() if v}
    for row in answer.get("ad_object_ids") or []:
        if not isinstance(row, dict) or not row.get("copied_id"):
            continue
        key = TYPE_KEYS.get(str(row.get("ad_object_type") or ""))
        if key and (key == "creative_id" or sources.get(str(row.get("source_id"))) == key):
            out.setdefault(key, str(row["copied_id"]))
    return out


def copy_live(db: Session, settings: Settings, draft_id: str, *, transport=None, idempotency_key: str | None = None, actor=None):
    """A PAUSED deep copy on Meta, tracked as a new live Ad Studio draft (and NADIA campaign when the source has one)
    linked to the copied Meta ids. Returns ``controls.ControlResult`` whose draft is the new copy (or the source when the
    copy was refused or not confirmed)."""
    from . import controls
    from .studio import service as studio

    actor = actor or controls.Actor(None)
    source = controls._draft(db, draft_id)

    def precheck(d: AdsStudioDraft) -> None:
        if (reason := copy_blocker(db, d)) is not None:
            raise CopyNotAllowed("This ad cannot be copied on Meta in its current state.", details={"reason": reason})

    precheck(source)
    new_id = f"ads_{secrets.token_hex(8)}"
    campaign_id = str(source.meta_ids["campaign_id"])
    request = {"object_id": campaign_id, "body": COPY_BODY, "source_ids": dict(source.meta_ids or {}), "copied_draft_id": new_id,
               "previous_draft_status": source.status, "ads_in_campaign": 1}
    begun, _ = controls._prepare(db, settings, source, operation="copy", request=request, idempotency_key=idempotency_key, actor=actor,
                                 precheck=precheck, eligibility_action="publish", transport=transport,
                                 intent={"action": "copy", "campaign": campaign_id})
    if begun.replay:
        copied = db.get(AdsStudioDraft, (begun.op.request or {}).get("copied_draft_id") or "")
        return controls.ControlResult(copied or controls._draft(db, draft_id), begun.op, True)
    client, source, op = controls._begin_execute(db, settings, begun.op.id, draft_id,
                                                 lambda d: studio._client_for(db, settings, d, transport, write=True), precheck, actor=actor)
    with client:
        with controls.provider_writes(db, source.workspace_id, "ads.copy"):
            try:
                answer = client.copy_campaign(campaign_id, dict(COPY_BODY))
            except MetaPublishError as exc:
                if exc.ambiguous:
                    return _unconfirmed(db, controls, source, op, exc.safe_message, {})
                operations.reject(op, "provider_rejected", exc.safe_message)
                controls._audit(db, source, op, "Ad Studio: copy refused by Meta",
                                f"Meta refused to copy Ad Studio draft {source.id}; nothing was created in NADIA.")
                db.commit()
                raise controls._meta_error(exc) from None
        ids = parse_copy(answer if isinstance(answer, dict) else {}, source.meta_ids or {})
        if not all(ids.get(k) for k in ("campaign_id", "ad_set_id", "ad_id")):
            return _unconfirmed(db, controls, source, op, "Meta answered without the ids of every copied object.", ids)
        operations.confirm(op, provider_ids=ids)
        state = controls._read_back(client, ids)  # reads only: what Meta reports for each copy
    copied = _new_draft(db, source, new_id, ids, state, op)
    operations.add_evidence(op, "provider_read", "copy_status", {k: (v or {}).get("status") for k, v in state.items()})
    controls._audit(db, copied, op, "Ad Studio: campaign copied on Meta (paused)",
                    f"Copied Meta campaign of draft {source.id} as draft {copied.id}, created PAUSED.",
                    extra={"from": source.id, "copiedIds": ids})
    db.flush()
    return controls.ControlResult(copied, op)


def _unconfirmed(db: Session, controls, source: AdsStudioDraft, op, message: str, ids: dict):
    operations.mark_unknown(op, "unconfirmed_write", message, provider_ids=ids or None)
    operations.mark_draft_unresolved(source, op, message)
    operations.notify_unresolved(db, op)
    controls._audit(db, source, op, "Ad Studio: Meta copy unconfirmed",
                    f"Meta did not confirm the copy of Ad Studio draft {source.id}; NADIA will not resend it. Check Ads Manager for a "
                    "paused copy.")
    db.flush()
    return controls.ControlResult(source, op)


def _new_draft(db: Session, source: AdsStudioDraft, new_id: str, ids: dict, state: dict, op) -> AdsStudioDraft:
    from . import controls

    statuses = [(state.get(k) or {}).get("status") for k in ("campaign", "ad_set", "ad")]
    running = any(s == "ACTIVE" for s in statuses)
    now = utcnow().isoformat(timespec="seconds")
    result: dict[str, Any] = {"copied_from": source.id, "copied_from_meta_ids": dict(source.meta_ids or {}), "copy_operation_id": op.id,
                              "published_at": now, "provider_state": controls.provider_state_record(state, source="provider_read")}
    if (source.result or {}).get("image_source"):
        result["image_source"] = source.result["image_source"]
    if running:
        result["activated_at"] = now
    campaign = _copy_campaign_row(db, source, new_id)
    draft = AdsStudioDraft(
        id=new_id, brief=_copy.deepcopy(source.brief or {}), copy=_copy.deepcopy(source.copy or {}), targeting=_copy.deepcopy(source.targeting or {}),
        mode="live", status="active" if running else "built", guardrails=dict(source.guardrails or {}), platform=source.platform or "both",
        campaign_id=campaign.id if campaign is not None else None, result=result,
        meta_ids={k: v for k, v in ids.items() if k in ("campaign_id", "ad_set_id", "ad_id", "creative_id")},
        payload=_copy.deepcopy(source.payload or {}), created_by_member_id=op.initiated_by_member_id,
        error=("Meta reports this copy as ACTIVE although NADIA asked for PAUSED. Pause it now if it should not run."
               if running else None),
        image=source.image, image_content_type=source.image_content_type, ad_account_id=source.ad_account_id)
    db.add(draft)
    db.flush()
    if campaign is not None:
        campaign.studio_draft_id = draft.id
        campaign.status = CampaignStatus("active" if running else "paused")
        db.flush()
    return draft


def _copy_campaign_row(db: Session, source: AdsStudioDraft, new_id: str) -> Campaign | None:
    """A NADIA campaign for the copy, cloned from the source draft's campaign (none when the source has none)."""
    from app.services.core import _next_campaign_code
    from app.services.common import next_position_first

    base = db.get(Campaign, source.campaign_id) if source.campaign_id else None
    if base is None:
        return None
    row = Campaign(
        id=f"cmp-{secrets.token_hex(4)}", code=_next_campaign_code(db), name=f"{base.name} (copy)"[:200], objective=base.objective,
        focus=base.focus, status=CampaignStatus("paused"), start_date=None, end_date=None, platform=base.platform, account_id=base.account_id,
        instagram_connection_id=base.instagram_connection_id,
        creatives_count=base.creatives_count, creatives_note=base.creatives_note, owner=base.owner, budget_inr=base.budget_inr,
        lead_goal=base.lead_goal, primary_age_group=base.primary_age_group, target_regions=list(base.target_regions or []),
        hashtags=list(base.hashtags or []), health=None, position=next_position_first(db, Campaign.position))
    db.add(row)
    db.flush()
    return row
