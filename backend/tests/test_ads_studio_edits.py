"""Batch 17 M2 (P1-13): editing a published ad set / ad, one journalled change at a time. Meta is simulated; nothing
here reaches real Meta or spends money.

Documented Meta contract used (Marketing API ad set and ad references): ``POST /{ad_set_id}`` takes ``targeting``,
``bid_amount`` and ``end_time``; ``POST /{ad_id}`` updates fields used at creation (``name``), never ``adset_id``;
ARCHIVED objects allow only name and a status change to DELETED. Not established (not offered): replacing an ad's creative.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.errors import UnprocessableError
from app.models import AdsOperation, AdsStudioDraft
from app.services.ads import edits

from .test_ads_safety import RECONCILE_SETTINGS, Scripted, _reconcile, _reconcile_settings, bound, posts, published, ready  # noqa: F401
from .test_ads_studio_api import LIVE, api, declare, reference, set_limit, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def edit(client, draft_id, obj, field, value, key=None):
    return client.post(api(f"/ads/studio/drafts/{draft_id}/edits"), json={"object": obj, "field": field, "value": value},
                       headers={"Idempotency-Key": key} if key else {})


def future(days=5) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0).isoformat()


def test_edit_options_follow_the_strategy_budget_type_and_state(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    dry = ready(admin)
    assert dry["editOptions"]["adSet"] == [] and dry["editOptions"]["reason"] == "not_published"  # AC-P1-13c
    d = published(admin, meta)
    opts = d["editOptions"]
    assert opts["adSet"] == ["targeting", "end_time"] and opts["ad"] == ["name"]  # no bid amount without a cap strategy
    assert "creative" in opts["notOffered"] and "budget_type" in opts["notOffered"]
    capped = published(admin, meta, targeting={"bidStrategy": "COST_CAP", "bidAmount": 80})
    assert capped["editOptions"]["adSet"] == ["targeting", "bid_amount", "end_time"]
    lifetime = published(admin, meta, targeting={"budgetType": "lifetime", "lifetimeBudget": 1000, "endTime": future(4)})
    assert "end_time" not in lifetime["editOptions"]["adSet"]  # would change the daily rate the spending guard checks


def test_a_viewer_or_editor_is_offered_nothing_and_refused(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    viewer = studio("usr-ananya", meta=meta, **LIVE)  # Editor: no ads:manage
    seen = viewer.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert seen["editOptions"]["adSet"] == [] and seen["editOptions"]["reason"] == "permission"
    meta.requests.clear()
    assert edit(viewer, d["id"], "ad", "name", "x").status_code == 403 and not posts(meta)


def test_ad_set_edits_send_one_field_and_update_nadia_after_meta_confirms(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta, targeting={"bidStrategy": "LOWEST_COST_WITH_BID_CAP", "bidAmount": 12.5})
    meta.requests.clear()
    r = edit(admin, d["id"], "ad_set", "targeting", {"ageMin": 25, "ageMax": 50, "gender": "all"})
    assert r.status_code == 200, r.text
    [(method, path, body)] = posts(meta)
    assert (method, path) == ("POST", "id_adsets")
    assert body["targeting"]["age_min"] == 25 and body["targeting"]["age_max"] == 50 and "genders" not in body["targeting"]
    assert body["targeting"]["geo_locations"] == d["payload"]["ad_set"]["targeting"]["geo_locations"]  # full spec, places unchanged
    out = r.json()
    assert out["targeting"]["ageMin"] == 25 and out["targeting"]["gender"] == "all" and out["operation"]["operation"] == "edit"
    assert out["operation"]["state"] == "confirmed"
    meta.requests.clear()
    assert edit(admin, d["id"], "ad_set", "bid_amount", 15).status_code == 200
    assert posts(meta) == [("POST", "id_adsets", {"bid_amount": 1500})]
    meta.requests.clear()
    end = future(9)
    assert edit(admin, d["id"], "ad_set", "end_time", end).status_code == 200
    assert posts(meta) == [("POST", "id_adsets", {"end_time": end})]
    meta.requests.clear()
    named = edit(admin, d["id"], "ad", "name", "  Synthetic   ad name ")
    assert named.status_code == 200 and posts(meta) == [("POST", "id_ads", {"name": "Synthetic ad name"})]
    with bound(connection) as s:
        ops = list(s.scalars(select(AdsOperation).where(AdsOperation.draft_id == d["id"], AdsOperation.operation == "edit")))
        assert len(ops) == 4 and {o.state for o in ops} == {"confirmed"}
        row = s.get(AdsStudioDraft, d["id"])
        assert row.payload["ad_set"]["bid_amount"] == 1500 and row.payload["ad_set"]["end_time"] == end
        assert row.result["ad_name"] == "Synthetic ad name"


def test_unsupported_edits_are_refused_before_anything_is_sent(studio, reference, live_dev_workspace):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)  # lowest cost: no bid amount
    meta.requests.clear()
    assert edit(admin, d["id"], "ad_set", "bid_amount", 10).json()["error"]["code"] == "edit_not_allowed"
    assert edit(admin, d["id"], "ad", "end_time", future()).json()["error"]["code"] == "edit_not_allowed"
    assert edit(admin, d["id"], "ad_set", "end_time", "2020-01-01T00:00:00+00:00").status_code == 422
    assert edit(admin, d["id"], "ad_set", "end_time", "2030-01-01T00:00:00").status_code == 422  # no offset
    assert edit(admin, d["id"], "ad_set", "targeting", {"ageMin": 40, "ageMax": 30, "gender": "all"}).status_code == 422
    assert admin.post(api(f"/ads/studio/drafts/{d['id']}/edits"), json={"object": "ad", "field": "creative", "value": "x"}).status_code == 422
    assert not posts(meta)


def test_archived_objects_offer_no_edits(studio, reference, live_dev_workspace, connection):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)
    with bound(connection) as s:
        row = s.get(AdsStudioDraft, d["id"])
        row.result = {**row.result, "provider_state": {"objects": {"ad_set": {"status": "ARCHIVED"}, "ad": {"status": "DELETED"}}}}
        s.commit()
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert out["editOptions"]["adSet"] == [] and out["editOptions"]["ad"] == []
    meta.requests.clear()
    assert edit(admin, d["id"], "ad", "name", "x").status_code == 409 and not posts(meta)


def test_special_category_targeting_restrictions_still_apply():
    # A declared restricted category (X-13 / D-12 per-ad declaration) is re-checked on every targeting edit (fail closed).
    draft = AdsStudioDraft(id="ads_synthetic", brief={"special_ad_category": {"status": "declared", "categories": ["FINANCIAL_PRODUCTS_SERVICES"]}},
                           targeting={"gender": "all"}, payload={"ad_set": {"targeting": {"age_min": 18, "age_max": 65,
                                                                                         "geo_locations": {"regions": [{"key": "1"}]}}}})
    with pytest.raises(UnprocessableError) as exc:
        edits.build_change(draft, "ad_set", "targeting", {"ageMin": 18, "ageMax": 65, "gender": "female"})
    assert exc.value.details["violations"][0]["rule"] == "gender"
    with pytest.raises(UnprocessableError):
        edits.build_change(draft, "ad_set", "targeting", {"ageMin": 30, "ageMax": 65, "gender": "all"})
    ok = edits.build_change(draft, "ad_set", "targeting", {"ageMin": 18, "ageMax": 65, "gender": "all"})
    assert ok["fields"]["targeting"]["geo_locations"] == {"regions": [{"key": "1"}]}


def test_a_rejected_edit_leaves_nadia_unchanged(studio, reference, live_dev_workspace, connection):
    meta = Scripted(reject={("POST", "id_ads")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta)  # publish posts to act_42/ads, not id_ads
    before = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    r = edit(admin, d["id"], "ad", "name", "Refused name")
    assert r.status_code == 502 and TOKEN not in r.text
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["payload"] == before["payload"] and after["targeting"] == before["targeting"]  # AC-P1-13b
    assert after["operation"]["state"] == "rejected" and after["status"] == "built"
    with bound(connection) as s:
        assert "ad_name" not in (s.get(AdsStudioDraft, d["id"]).result or {})


def test_an_unconfirmed_edit_is_never_resent_and_reconciliation_reads_meta(studio, reference, live_dev_workspace, connection):
    class Reader(FakeMeta):
        def handle(self, request: httpx.Request):
            if request.method == "GET" and request.url.path.endswith("/id_adsets"):
                self.requests.append(("GET", "id_adsets", None, request))
                return httpx.Response(200, json={"id": "id_adsets", "targeting": {"age_min": 30, "age_max": 60}})
            return super().handle(request)

    meta = Scripted(timeout={("POST", "id_adsets")})
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = published(admin, meta, targeting={"gender": "all"})
    out = edit(admin, d["id"], "ad_set", "targeting", {"ageMin": 30, "ageMax": 60, "gender": "all"}).json()
    assert out["status"] == "unresolved" and out["operation"]["state"] == "unknown"
    assert out["editOptions"]["adSet"] == [] and out["editOptions"]["reason"] == "operation_open"
    sent = len(posts(meta))
    assert edit(admin, d["id"], "ad", "name", "x").status_code == 409 and len(posts(meta)) == sent
    reader = Reader()
    done = _reconcile(connection, out["operation"]["id"], reader)
    assert done.decided and done.state == "confirmed" and not posts(reader)
    after = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert after["targeting"]["ageMin"] == 30 and after["status"] == "built"


def test_demo_workspace_never_edits(studio, reference):
    meta = FakeMeta()
    admin = studio("usr-rahul", meta=meta, **LIVE)  # default fixture workspace is the demo workspace
    me = admin.get(api("/ads/studio/drafts")).status_code
    assert me == 200
    d = ready(admin)
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}")).json()
    assert out["workspaceDemo"] is True and out["editOptions"]["reason"] == "demo"
    meta.requests.clear()
    assert edit(admin, d["id"], "ad", "name", "x").status_code in (403, 409) and not posts(meta)
