"""P1-4: people reply to, hide and delete Instagram comments (mocked Meta; never a real call).

AC-P1-4a each action stores Meta's result and changes the row only after Meta confirms; AC-P1-4b Editor or higher;
AC-P1-4c mocked failures leave the row unchanged. Also: read-only mode, another workspace's comment, missing permission.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import InstagramComment, InstagramConnection, InstagramMedia
from app.services.common import utcnow

from .conftest import DEV_WORKSPACE, api, make_workspace_live
from .test_instagram_publishing import FakePublishMeta, account, ads_meta, client_as, make_app, owner  # noqa: F401 — fixtures

TOP, REPLY_ID = "ig-top-1", "ig-reply-9"


class FakeCommentMeta(FakePublishMeta):
    def __init__(self) -> None:
        super().__init__()
        self.scopes = [*self.scopes, "instagram_manage_comments"]
        self.comment_fail: list[httpx.Response] = []
        self.writes: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith(f"/v26.0/{TOP}") or path.startswith("/v26.0/ig-gone"):
            self.writes.append(request)
            if self.comment_fail:
                return self.comment_fail.pop(0)
            if path.endswith("/replies"):
                return httpx.Response(200, json={"id": REPLY_ID})
            return httpx.Response(200, json={"success": True})
        return super().handle(request)


@pytest.fixture
def meta() -> FakeCommentMeta:
    return FakeCommentMeta()


@pytest.fixture
def comment(account, connection) -> str:
    make_workspace_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        now = utcnow()
        s.add(InstagramMedia(id="igm_p14", workspace_id=DEV_WORKSPACE, connection_id=account, ig_media_id="m-p14",
                             first_seen_at=now, last_seen_at=now))
        s.flush()
        s.add(InstagramComment(id="igcm_top1", workspace_id=DEV_WORKSPACE, connection_id=account, media_id="igm_p14", ig_comment_id=TOP,
                               text="Is there a fee?", username="someone", hidden=False, commented_at=now, first_seen_at=now, last_seen_at=now))
        s.commit()
    return "igcm_top1"


def stored(connection, cid: str) -> InstagramComment | None:
    with Session(bind=connection) as s:
        return s.get(InstagramComment, cid)


def test_reply_hide_delete_change_the_row_only_after_meta_confirms(owner, comment, meta, connection):
    r = owner.post(api(f"/integrations/instagram/comments/{comment}/reply"), json={"message": "  DM us please  "})
    assert r.status_code == 200, r.text
    assert r.json()["igCommentId"] == REPLY_ID and r.json()["parentIgCommentId"] == TOP and r.json()["text"] == "DM us please"
    assert parse_qs(meta.writes[-1].content.decode())["message"] == ["DM us please"]
    assert meta.writes[-1].url.path == f"/v26.0/{TOP}/replies"

    h = owner.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True})
    assert h.status_code == 200 and h.json()["hidden"] is True and stored(connection, comment).hidden is True
    assert parse_qs(meta.writes[-1].content.decode())["hide"] == ["true"]

    d = owner.delete(api(f"/integrations/instagram/comments/{comment}"))
    assert d.status_code == 200 and d.json() == {"ok": True, "id": comment}
    assert meta.writes[-1].method == "DELETE"
    with Session(bind=connection) as s:
        assert s.scalar(select(InstagramComment).where(InstagramComment.ig_comment_id.in_((TOP, REPLY_ID)))) is None


@pytest.mark.parametrize("failure, status", [
    (httpx.Response(400, json={"error": {"message": "x", "type": "OAuthException", "code": 10}}), 403),
    (httpx.Response(500, json={"error": {"message": "x", "code": 2}}), 503),
    (httpx.Response(200, json={"success": False}), 422),
])
def test_failures_leave_the_row_unchanged(owner, comment, meta, connection, failure, status):
    meta.comment_fail = [failure] * 6
    assert owner.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True}).status_code == status
    assert stored(connection, comment).hidden is False
    if failure.status_code != 200:
        assert owner.post(api(f"/integrations/instagram/comments/{comment}/reply"), json={"message": "hi"}).status_code == status
        assert owner.delete(api(f"/integrations/instagram/comments/{comment}")).status_code == status
        assert stored(connection, comment) is not None
    with Session(bind=connection) as s:
        assert s.scalar(select(InstagramComment).where(InstagramComment.parent_ig_comment_id == TOP)) is None


def test_an_invalid_token_marks_the_account_for_reconnection(owner, comment, meta, connection, account):
    meta.comment_fail = [httpx.Response(400, json={"error": {"message": "x", "type": "OAuthException", "code": 190}})]
    assert owner.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True}).status_code == 409
    with Session(bind=connection) as s:
        assert s.get(InstagramConnection, account).status.value == "needs_reauth"


def test_editor_can_act_viewer_cannot(client_as, comment, meta, connection):
    from app.models import TeamMember, User
    from app.services.auth import hash_password

    from .conftest import TEST_PASSWORD

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        user = User(id="usr_test_viewer", email="viewer@eko.example", name="Vani Viewer", password_hash=hash_password(TEST_PASSWORD))
        s.add(user)
        s.flush()
        s.add(TeamMember(id="usr-viewer", workspace_id=DEV_WORKSPACE, user_id=user.id, name=user.name, email=user.email, role="Analyst",
                         access="Viewer", status="active", last_active_label="Active now", position=99))
        s.commit()
    viewer = client_as("viewer")
    for r in (viewer.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True}),
              viewer.post(api(f"/integrations/instagram/comments/{comment}/reply"), json={"message": "hi"}),
              viewer.delete(api(f"/integrations/instagram/comments/{comment}"))):
        assert r.status_code == 403
    assert meta.writes == []
    assert client_as("usr-ananya").post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True}).status_code == 200


def test_read_only_mode_and_missing_permission_send_nothing(owner, comment, meta, connection, account):
    from app.services import demo_policy

    demo_policy._mode = "read_only"
    try:
        r = owner.post(api(f"/integrations/instagram/comments/{comment}/reply"), json={"message": "hi"})
    finally:
        demo_policy._mode = "live"
    assert r.status_code in (403, 409) and r.json()["error"]["code"] == "integration_read_only" and meta.writes == []
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(InstagramConnection).where(InstagramConnection.id == account).values(granted_scopes=["instagram_basic"]))
        s.commit()
    r = owner.delete(api(f"/integrations/instagram/comments/{comment}"))
    assert r.status_code == 409 and r.json()["error"]["details"]["reason"] == "scope_missing" and meta.writes == []


def test_another_workspaces_comment_is_not_found(owner, comment, meta, connection):
    from app.models import Workspace

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id="ws-other-p14", name="Other", plan="Starter", timezone="UTC", currency="INR", is_demo=False,
                        reporting_start=date(2026, 11, 1), reporting_end=date(2026, 11, 30), reporting_label="Nov",
                        baseline_start=date(2026, 10, 1), baseline_end=date(2026, 10, 31), baseline_label="Oct", last_synced_label="never"))
        s.flush()
        s.execute(update(InstagramComment).where(InstagramComment.id == comment).values(workspace_id="ws-other-p14"))
        s.commit()
    assert owner.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True}).status_code == 404
    assert meta.writes == []


def test_reply_validation_and_unknown_comment(owner, comment, meta):
    assert owner.post(api(f"/integrations/instagram/comments/{comment}/reply"), json={"message": "   "}).status_code == 422
    assert owner.post(api("/integrations/instagram/comments/igcm_missing0/hide"), json={"hidden": True}).status_code == 404
    assert meta.writes == []


def test_a_demo_workspace_never_sends(owner, comment, meta, connection):
    from app.models import Workspace

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Workspace).where(Workspace.id == DEV_WORKSPACE).values(is_demo=True))
        s.commit()
    r = owner.post(api(f"/integrations/instagram/comments/{comment}/hide"), json={"hidden": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "demo_workspace" and meta.writes == []

