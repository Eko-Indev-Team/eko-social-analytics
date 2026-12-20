"""Batch 17 M3 (P1-13): copying a published campaign on Meta, always PAUSED, tracked as a new NADIA draft (and
campaign) linked to the copied Meta ids. Meta is simulated; nothing here reaches real Meta.

Documented contract used: ``POST /{campaign_id}/copies`` with ``deep_copy`` and ``status_option`` (PAUSED is the
default; NADIA sends it explicitly); the answer is ``{copied_campaign_id, ad_object_ids: [{ad_object_type, source_id,
copied_id}]}``. The object-type spellings and the PAUSED result are verified live later (Kind M): NADIA fails closed.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.models import AdsOperation, AdsStudioDraft, Campaign
from app.services.ads import copies

from .test_ads_safety import _reconcile, _reconcile_settings, bound, posts, published  # noqa: F401
from .test_ads_studio_api import LIVE, api, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

ANSWER = {"copied_campaign_id": "cp_campaign", "ad_object_ids": [
    {"ad_object_type": "campaign", "source_id": "id_campaigns", "copied_id": "cp_campaign"},
    {"ad_object_type": "ad_set", "source_id": "id_adsets", "copied_id": "cp_adset"},
    {"ad_object_type": "ad", "source_id": "id_ads", "copied_id": "cp_ad"},
    {"ad_object_type": "unique_adcreative", "source_id": "id_adcreatives", "copied_id": "cp_creative"}]}


class Copier(FakeMeta):
    def __init__(self, answer=None, status=200, timeout=False, **kw):
        super().__init__(**kw)
        self.answer, self.status, self.timeout = answer if answer is not None else ANSWER, status, timeout

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/copies"):
            import json

            path = request.url.path.split("/", 2)[2]
            self.requests.append(("POST", path, json.loads(request.content), request))
            if self.timeout:
                raise httpx.ReadTimeout("no answer")
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": f"Invalid parameter (access_token={TOKEN})", "code": 100}})
            return httpx.Response(200, json=self.answer)
        return super().handle(request)


def copy(client, draft_id, key=None):
    return client.post(api(f"/ads/studio/drafts/{draft_id}/copies"), headers={"Idempotency-Key": key} if key else {})


def test_parse_copy_keeps_only_the_drafts_own_objects():
    ids = copies.parse_copy(ANSWER, {"campaign_id": "id_campaigns", "ad_set_id": "id_adsets", "ad_id": "id_ads"})
    assert ids == {"campaign_id": "cp_campaign", "ad_set_id": "cp_adset", "ad_id": "cp_ad", "creative_id": "cp_creative"}
    stray = {"copied_campaign_id": "c", "ad_object_ids": [{"ad_object_type": "ad", "source_id": "someone_else", "copied_id": "x"}]}
    assert copies.parse_copy(stray, {"ad_id": "id_ads"}) == {"campaign_id": "c"}


def test_a_copy_is_paused_journalled_and_linked_to_the_new_meta_ids(studio, reference, live_dev_workspace, connection):
    meta = Copier()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    assert d["canCopy"] is True
    meta.requests.clear()
    r = copy(admin, d["id"], key="copy-synthetic-1")
    assert r.status_code == 200, r.text
    [(method, path, body)] = posts(meta)
    assert (method, path, body) == ("POST", "id_campaigns/copies", {"deep_copy": True, "status_option": "PAUSED"})
    out = r.json()
    assert out["id"] != d["id"] and out["mode"] == "live" and out["status"] == "built"  # AC-P1-13a: PAUSED, a new draft
    assert out["providerState"]["objects"]["campaign"]["status"] == "PAUSED"
    src = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()  # the journal entry belongs to the source's target
    assert src["operation"]["operation"] == "copy" and src["operation"]["state"] == "confirmed" and src["status"] == "built"
    with bound(connection) as s:
        row = s.get(AdsStudioDraft, out["id"])
        assert row.meta_ids == {"campaign_id": "cp_campaign", "ad_set_id": "cp_adset", "ad_id": "cp_ad", "creative_id": "cp_creative"}
        assert row.result["copied_from"] == d["id"]
        op = s.scalars(select(AdsOperation).where(AdsOperation.operation == "copy")).one()
        assert op.request["copied_draft_id"] == out["id"] and op.provider_ids["campaign_id"] == "cp_campaign"
        source = s.get(AdsStudioDraft, d["id"])
        assert source.meta_ids["campaign_id"] == "id_campaigns"  # the source is untouched
    # A retried request with the same key replays: no second copy.
    meta.requests.clear()
    again = copy(admin, d["id"], key="copy-synthetic-1")
    assert again.status_code == 200 and again.json()["id"] == out["id"] and not posts(meta)


def test_a_copy_of_a_campaign_linked_draft_creates_a_linked_nadia_campaign(studio, reference, live_dev_workspace, connection):
    meta = Copier()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    made = admin.post(api("/campaigns"), json={"name": "Synthetic campaign", "objective": "Lead Generation", "platform": "facebook",
                                               "status": "draft", "studioDraftId": d["id"]})
    assert made.status_code in (200, 201), made.text
    out = copy(admin, d["id"]).json()
    with bound(connection) as s:
        row = s.get(AdsStudioDraft, out["id"])
        campaign = s.get(Campaign, row.campaign_id)
        assert campaign.id != made.json()["id"] and campaign.studio_draft_id == row.id and campaign.name == "Synthetic campaign (copy)"
        assert str(campaign.status.value if hasattr(campaign.status, "value") else campaign.status) == "paused"


def test_a_copy_meta_reports_active_is_shown_as_active_with_a_warning(studio, reference, live_dev_workspace):
    meta = Copier()
    meta.statuses["cp_ad"] = "ACTIVE"
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    out = copy(admin, d["id"]).json()
    assert out["status"] == "active" and "ACTIVE although NADIA asked for PAUSED" in out["error"]  # never claimed as paused


def test_a_refused_copy_creates_nothing(studio, reference, live_dev_workspace, connection):
    meta = Copier(status=400)
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    r = copy(admin, d["id"])
    assert r.status_code == 502 and TOKEN not in r.text
    with bound(connection) as s:
        assert s.scalars(select(AdsStudioDraft).where(AdsStudioDraft.id != d["id"], AdsStudioDraft.mode == "live")).all() == [] or all(
            (x.result or {}).get("copied_from") is None for x in s.scalars(select(AdsStudioDraft)))
        assert s.scalars(select(AdsOperation).where(AdsOperation.operation == "copy")).one().state == "rejected"


@pytest.mark.parametrize("answer", [{}, {"copied_campaign_id": "cp_campaign", "ad_object_ids": []}])
def test_an_unconfirmed_copy_is_never_resent_and_goes_to_a_person(studio, reference, live_dev_workspace, connection, answer):
    meta = Copier(answer=answer)
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    out = copy(admin, d["id"]).json()
    assert out["id"] == d["id"] and out["status"] == "unresolved" and out["operation"]["state"] == "unknown"
    assert out["canCopy"] is False and out["copyBlocked"] == "operation_open"
    sent = len(posts(meta))
    assert copy(admin, d["id"]).status_code == 409 and len(posts(meta)) == sent
    done = _reconcile(connection, out["operation"]["id"], FakeMeta())
    assert done.decided is False and done.state == "reconciliation_required"


def test_a_timeout_is_unknown(studio, reference, live_dev_workspace):
    meta = Copier(timeout=True)
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    out = copy(admin, d["id"]).json()
    assert out["operation"]["state"] == "unknown" and "will not resend" in out["error"]


def test_copies_are_refused_for_dry_runs_viewers_and_archived_objects(studio, reference, live_dev_workspace, connection):
    meta = Copier()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    editor = studio("usr-ananya", meta=meta, **LIVE)
    meta.requests.clear()
    assert editor.get(api(f"/ads/studio/drafts/{d['id']}")).json()["copyBlocked"] == "permission"
    assert copy(editor, d["id"]).status_code == 403
    with bound(connection) as s:
        row = s.get(AdsStudioDraft, d["id"])
        row.result = {**row.result, "provider_state": {"objects": {"campaign": {"status": "ARCHIVED"}}}}
        s.commit()
    assert admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()["copyBlocked"] == "archived"
    r = copy(admin, d["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "copy_not_allowed"
    assert not posts(meta)
