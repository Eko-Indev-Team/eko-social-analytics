"""Batch 17 M5 (P1-10): interest/behaviour search, flexible_spec, delivery estimate. Meta is simulated (synthetic ids)."""

from __future__ import annotations

import json

import httpx
import pytest

from .test_ads_safety import posts, ready  # noqa: F401
from .test_ads_studio_api import LIVE, api, declare, make_draft, reference, studio  # noqa: F401 — imported fixtures
from .test_ads_studio_rules import TOKEN, FakeMeta

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

INTERESTS = [{"id": 6003000000001, "name": "Personal finance", "path": ["Interests", "Business", "Personal finance"]},
             {"id": "6003000000002", "name": "Small business", "path": ["Interests", "Business"], "secret": "x"},
             {"id": "javascript:1", "name": "bad id"}, {"id": "6003000000003"}]
BEHAVIOURS = [{"id": "6002000000001", "name": "Small business owners", "audience_size_lower_bound": 1000, "audience_size_upper_bound": 2000,
               "path": ["Behaviors"]}, {"id": "6002000000002", "name": "Frequent travellers", "path": ["Behaviors"]}]


class Searcher(FakeMeta):
    def __init__(self, estimate=None, status=200, **kw):
        super().__init__(**kw)
        self.estimate = estimate if estimate is not None else {"data": [{"estimate_mau_lower_bound": 12000, "estimate_mau_upper_bound": 15000,
                                                                          "estimate_dau": 900, "estimate_ready": True}]}
        self.status = status

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, p = request.url.path, request.url.params
        if request.method == "GET" and (path.endswith("/search") and p.get("type") in ("adinterest", "adTargetingCategory")
                                        or path.endswith("/delivery_estimate")):
            self.requests.append(("GET", path.split("/", 2)[2], dict(p), request))
            if self.status != 200:
                return httpx.Response(self.status, json={"error": {"message": f"nope access_token={TOKEN}", "code": 100}})
            if path.endswith("/delivery_estimate"):
                return httpx.Response(200, json=self.estimate)
            return httpx.Response(200, json={"data": INTERESTS if p["type"] == "adinterest" else BEHAVIOURS})
        return super().handle(request)


PICKED = [{"kind": "interests", "id": "6003000000001", "name": "Personal finance"},
          {"kind": "behaviors", "id": "6002000000001", "name": "Small business owners"},
          {"kind": "interests", "id": "6003000000001", "name": "dup"}]


def test_interest_search_relays_metas_search_and_passes_only_ids_names_paths(studio, reference, live_dev_workspace):  # AC-P1-10c
    meta = Searcher()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    r = admin.get(api("/ads/studio/interests"), params={"q": "  finance "})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["available"] and [x["id"] for x in out["results"]] == ["6003000000001", "6003000000002"]
    assert "secret" not in r.text and out["results"][0]["path"][-1] == "Personal finance"
    [(_m, path, params, _r)] = meta.requests
    assert path == "search" and params["type"] == "adinterest" and params["q"] == "finance" and not posts(meta)


def test_behaviour_search_filters_metas_list_by_name(studio, reference, live_dev_workspace):
    meta = Searcher()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    out = admin.get(api("/ads/studio/interests"), params={"q": "business", "kind": "behaviors"}).json()
    assert [x["name"] for x in out["results"]] == ["Small business owners"] and out["results"][0]["audienceUpper"] == 2000
    assert meta.requests[0][2]["class"] == "behaviors"


def test_search_in_a_sample_workspace_or_on_error_is_unavailable(studio, reference):
    meta = Searcher()
    demo = studio("usr-rahul", meta=meta, **LIVE)
    out = demo.get(api("/ads/studio/interests"), params={"q": "finance"}).json()
    assert out["available"] is False and out["reason"] == "demo" and out["results"] == [] and meta.requests == []
    assert demo.get(api("/ads/studio/interests"), params={"q": "x"}).status_code == 422


def test_search_errors_never_leak_the_token(studio, reference, live_dev_workspace):
    meta = Searcher(status=400)
    r = studio("usr-rahul", meta=meta, **LIVE).get(api("/ads/studio/interests"), params={"q": "finance"})
    assert r.json()["available"] is False and r.json()["reason"] == "meta_error" and TOKEN not in r.text


def test_picked_options_become_flexible_spec_ids(studio, reference, live_dev_workspace):  # AC-P1-10a
    admin = studio("usr-rahul", meta=Searcher(), **LIVE)
    d = make_draft(admin, targeting={"detailedTargeting": PICKED})
    spec = d["payload"]["ad_set"]["targeting"]["flexible_spec"]
    assert spec == [{"interests": [{"id": "6003000000001", "name": "Personal finance"}],
                     "behaviors": [{"id": "6002000000001", "name": "Small business owners"}]}]
    assert [x["id"] for x in d["targeting"]["detailedTargeting"]] == ["6003000000001", "6002000000001"]
    assert "exclusions" not in d["payload"]["ad_set"]["targeting"]
    bad = admin.post(api("/ads/studio/drafts"), json={**_body(), "targeting": {"detailedTargeting": [{"kind": "interests", "id": "abc"}]}})
    assert bad.status_code == 422


def _body():
    from .test_ads_studio_api import draft_body
    return draft_body()


def test_special_ad_categories_refuse_detailed_targeting(studio, reference, live_dev_workspace):  # D-12 fail closed
    meta = Searcher()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin, targeting={"detailedTargeting": PICKED[:1]})
    fin = declare(admin, d["id"], categories=("FINANCIAL_PRODUCTS_SERVICES",))
    assert "detailed_targeting" in {v["rule"] for v in fin["payload"]["review"]["special_ad_category_violations"]}
    blocked = admin.post(api(f"/ads/studio/drafts/{d['id']}/publish"))
    assert blocked.status_code == 422 and not posts(meta)


def test_estimate_is_metas_or_unavailable(studio, reference, live_dev_workspace):  # AC-P1-10b
    meta = Searcher()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin, targeting={"detailedTargeting": PICKED[:1]})
    meta.requests.clear()
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}/estimate")).json()
    assert out["available"] and (out["lower"], out["upper"], out["ready"]) == (12000, 15000, True)
    [(_m, path, params, _r)] = meta.requests
    assert path == "act_42/delivery_estimate" and params["optimization_goal"] == d["payload"]["ad_set"]["optimization_goal"]
    assert json.loads(params["targeting_spec"])["flexible_spec"][0]["interests"][0]["id"] == "6003000000001" and not posts(meta)


@pytest.mark.parametrize("answer", [{"data": []}, {"data": [{"estimate_mau_lower_bound": 9, "estimate_mau_upper_bound": 3}]},
                                    {"data": [{"users_lower_bound": 1, "users_upper_bound": 2}]}])
def test_an_unreadable_estimate_is_unavailable_not_guessed(studio, reference, live_dev_workspace, answer):
    meta = Searcher(estimate=answer)
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = ready(admin)
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}/estimate")).json()
    assert out["available"] is False and out["lower"] is None and out["reason"] == "unexpected_estimate"


def test_estimate_in_a_sample_workspace_never_calls_meta(studio, reference):
    meta = Searcher()
    admin = studio("usr-rahul", meta=meta, **LIVE)
    d = make_draft(admin)
    meta.requests.clear()
    out = admin.get(api(f"/ads/studio/drafts/{d['id']}/estimate")).json()
    assert out["available"] is False and out["reason"] == "demo" and meta.requests == []
