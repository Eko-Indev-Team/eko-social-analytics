"""Wave 0 advertising write policy: one server-side check for every Meta advertising write (B2, B3, B4, B7, B8).

:func:`authorize_ad_write` answers, before the operation is recorded **and again at send time**:

1. Is the workspace allowed to write to Meta at all? (demo workspace, server read-only integration mode: B5)
2. Is the credential allowed to write to this ad account? With a Facebook business connection the ad account must be the
   one selected for the workspace, the connection must grant ``ads_management`` for it and the ADVERTISE or MANAGE task
   (an empty task list is refused: B8). The Instagram-token path is held to the same rules (B7).
3. Is the target a NADIA object or an external one (created in Meta Ads Manager)? External targets need the workspace's
   ``external_ads_control`` (B3): ``off`` refuses everything, ``pause_only`` allows a pause, ``full`` allows pause,
   resume, budget, rename and ``create_ad`` (new PAUSED ads added to an existing ad set under its own budget; the
   campaign and ad set themselves are never edited by it). Nothing is ever deleted. Resume and budget increases still go through eligibility and the
   spending policy (callers do that), whatever this setting says.
4. Is the person still allowed? (``ads:manage``, active, same workspace; for agent actions the approving member: B4)

``upload_media`` ("Preview on Meta"): upload a draft's pictures and videos to the ad account's media library
(``/adimages``, ``/advideos``) and ask Meta for previews (``/generatepreviews``). It creates no campaign, ad set or ad and
edits nothing that exists, so it is always judged as a NADIA target; checks 1, 2 and 4 apply as for any write.

A refusal is :class:`AdWriteRefused` (409) with a ``reason``; nothing is sent.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, UnprocessableError
from app.models import AdsStudioDraft, TeamMember, Workspace
from app.services.demo_policy import ensure_provider_writes_allowed

ExternalControl = Literal["off", "pause_only", "full"]
EXTERNAL_MODES: tuple[str, ...] = ("off", "pause_only", "full")
# P1-13 "edit" and "copy" act only on objects NADIA created (never on external objects, whatever the external mode).
# "create_ad": add new ads (PAUSED) to an existing ad set, under that ad set's own budget (several ads, one budget).
# "upload_media": put a draft's pictures / videos in the ad account's media library and render Meta previews (no ad objects).
ACTIONS = ("publish", "activate", "resume", "pause", "budget", "rename", "edit", "copy", "create_ad", "upload_media")
PAUSE_ONLY = frozenset({"pause"})
FULL = frozenset({"pause", "activate", "resume", "budget", "rename", "create_ad"})
EXTERNAL_LABEL = "External campaign created in Ads Manager"


class AdWriteRefused(ConflictError):
    code = "ad_write_refused"


# ------------------------------------------------------------------------------------------------ classification
def draft_is_external(draft: AdsStudioDraft | None) -> bool:
    """A draft whose Meta ids a person adopted as *external* objects (B1 resolution marked "external")."""
    return bool(draft is not None and ((draft.result or {}).get("external_objects")))


def classify(db: Session, *, draft: AdsStudioDraft | None = None, campaign_id: str | None = None, ad_id: str | None = None) -> str:
    """``nadia``: created by a NADIA operation (an Ad Studio draft published it). ``external``: anything else, including
    an object a person attached to a draft as external. Unknown ownership is external (the safe side)."""
    if draft is not None and campaign_id is None and ad_id is None:
        from .studio import multi

        target = multi.target_of(draft)
        if target is not None:
            # Ads added to an existing ad set live in that ad set's campaign: they follow the campaign's ownership.
            return classify(db, campaign_id=str(target.get("campaign_id") or "")) if target.get("campaign_id") else "external"
    if draft is None and (campaign_id or ad_id):
        from .controls import draft_for_meta_object

        draft = (draft_for_meta_object(db, campaign_id=campaign_id) if campaign_id else None) or (
            draft_for_meta_object(db, ad_id=ad_id) if ad_id else None)
    if draft is None or draft_is_external(draft):
        return "external"
    return "nadia"


def external_control(db: Session, workspace_id: str) -> str:
    ws = db.get(Workspace, workspace_id)
    value = getattr(ws, "external_ads_control", None) or "off"
    return value if value in EXTERNAL_MODES else "off"


def set_external_control(db: Session, *, workspace_id: str, member_id: str, role: str, value: str) -> str:
    """Owner only, audited. Takes effect for queued work too: every write re-checks it at send time."""
    from app.services.audit import record_user_change
    from app.services.auth import ForbiddenError

    if role != "Owner":
        raise ForbiddenError("Only the workspace Owner can change whether NADIA may change external campaigns.",
                             details={"required": "Owner"})
    if value not in EXTERNAL_MODES:
        raise UnprocessableError("Choose off, pause_only or full.", details={"field": "externalAdsControl", "allowed": list(EXTERNAL_MODES)})
    ws = db.get(Workspace, workspace_id, with_for_update=True)
    before = ws.external_ads_control or "off"
    ws.external_ads_control = value
    db.flush()
    record_user_change(
        db, category="campaigns", kind="Ad Updated", icon="campaign", title="External campaign control changed",
        summary=f"Changing campaigns created outside NADIA (Ads Manager): {before} → {value}.",
        target_label="External campaigns", target_to="/ads/studio", module="Ads",
        payload={"type": "ADS_EXTERNAL_CONTROL", "before": before, "after": value, "member_id": member_id},
        narrative_suffix="Checked again when each change is sent, including changes already approved. NADIA never deletes ads.")
    return value


# ------------------------------------------------------------------------------------------------ checks
def check_external(db: Session, workspace_id: str, action: str, target: str) -> None:
    if target != "external":
        return
    mode = external_control(db, workspace_id)
    allowed = FULL if mode == "full" else PAUSE_ONLY if mode == "pause_only" else frozenset()
    if action not in allowed:
        if action == "create_ad":
            message = ("This ad set belongs to an external campaign created in Ads Manager. "
                       + ("The workspace does not allow NADIA to change external campaigns (Owner setting: off)." if mode == "off" else
                          "The workspace allows NADIA only to pause external campaigns, not to add ads to them (Owner setting: pause only).")
                       + " The workspace Owner can allow it in Ad Studio, card 'Campaigns created in Ads Manager', setting Full.")
            raise AdWriteRefused(message + " Nothing was sent.", details={"reason": "external_not_allowed", "externalAdsControl": mode,
                                                                          "action": action, "target": "external"})
        message = ("This is an external campaign created in Ads Manager. The workspace does not allow NADIA to change external "
                   "campaigns (Owner setting: off)." if mode == "off" else
                   f"This is an external campaign created in Ads Manager. NADIA can {action} only ads it created itself."
                   if mode == "full" else
                   f"This is an external campaign created in Ads Manager. The workspace allows NADIA only to pause external "
                   f"campaigns, not to {action} them.")
        raise AdWriteRefused(message + " Nothing was sent.", details={"reason": "external_not_allowed", "externalAdsControl": mode,
                                                                      "action": action, "target": "external"})


def check_credential(db: Session, workspace_id: str, *, credential_kind: str | None, ad_account_id: str | None) -> None:
    """B7 + B8. With a business connection, every write (Facebook or Instagram token) must target the workspace's selected
    ad account (B7). Writes with the business token also need ``ads_management`` and the ADVERTISE/MANAGE task (B8)."""
    from app.services.facebook import business

    row = business.connection(db, workspace_id)
    if row is None:
        return  # legacy server credential (bound to its own workspace) or an Instagram token without workspace OAuth
    account = (ad_account_id or "").removeprefix("act_")
    if not row.ad_account_id:
        raise AdWriteRefused("Select the workspace's ad account in Facebook settings before changing ads. Nothing was sent.",
                             details={"reason": "no_ad_account"})
    # P1-24: any ad account an Admin selected for this workspace (and still granted); never another one.
    if account and account not in business.ad_account_ids(db, row):
        raise AdWriteRefused("This change would use an ad account that is not selected for the workspace. Nothing was sent.",
                             details={"reason": "ad_account_mismatch", "credential": credential_kind})
    account = account or row.ad_account_id
    if credential_kind == "instagram":
        return  # the Instagram token's own ads_management grant is checked by the IG path; the business tasks describe another token
    tasks = next((set(a.get("tasks") or []) for a in row.ad_accounts or [] if a.get("id") == account), set())
    if not tasks:
        raise AdWriteRefused("NADIA cannot confirm the ADVERTISE task on the selected ad account (Meta sent no task list), so it "
                             "will not change ads. Nothing was sent.", details={"reason": "tasks_unknown"})
    if not tasks.intersection({"ADVERTISE", "MANAGE"}):
        raise AdWriteRefused("The selected ad account does not grant the ADVERTISE task. Nothing was sent.",
                             details={"reason": "task_missing"})
    granular = row.granular_scopes or {}
    if "ads_management" not in (row.scopes or []) or ("ads_management" in granular and account not in granular["ads_management"]):
        raise AdWriteRefused("Meta did not grant ads_management for the selected ad account. Nothing was sent.",
                             details={"reason": "scope_missing"})


def check_member(db: Session, workspace_id: str, member_id: str | None, initiated_by: str = "member") -> None:
    """B4: the requesting member (or the member who approved an agent action) is still active, still in the workspace and
    still holds ``ads:manage``. An agent action without an approving member is refused."""
    from app.services.permissions import has_permission

    if not member_id:
        if initiated_by.startswith("agent:"):
            raise AdWriteRefused("This agent action has no approving member, so NADIA will not change ads. Nothing was sent.",
                                 details={"reason": "no_approver"})
        return  # system work: reconciliation only reads
    member = db.get(TeamMember, member_id)
    access = getattr(getattr(member, "access", None), "value", getattr(member, "access", None))
    status = getattr(getattr(member, "status", None), "value", getattr(member, "status", None))
    if member is None or member.workspace_id != workspace_id or status != "active" or not has_permission(str(access), "ads:manage"):
        who = "The member who approved this action" if initiated_by.startswith("agent:") else "Your permission to change ads"
        raise AdWriteRefused(f"{who} no longer has permission to change ads. Nothing was sent.",
                             details={"reason": "authorization_changed"})


def authorize_ad_write(db: Session, *, workspace_id: str, action: str, target: str, credential_kind: str | None,
                       ad_account_id: str | None, member_id: str | None, initiated_by: str = "member") -> None:
    """The one policy check (see the module docstring). Called before recording the operation and again at send time."""
    if action not in ACTIONS:
        raise AdWriteRefused(f"NADIA does not {action} ads.", details={"reason": "action_not_supported"})
    ensure_provider_writes_allowed(db, workspace_id, f"ads.{action}")
    check_credential(db, workspace_id, credential_kind=credential_kind, ad_account_id=ad_account_id)
    check_external(db, workspace_id, action, target)
    check_member(db, workspace_id, member_id, initiated_by)
