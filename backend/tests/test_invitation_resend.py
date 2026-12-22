"""P2-4: invitation e-mail and Resend.

AC-P2-4: the old token is invalid after a resend; without SMTP the copy-link fallback is kept (the link is returned and
``emailSent`` is false). With SMTP the link is e-mailed after the commit; a failed send is reported, never hidden.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from app.services import mailer

from .conftest import api


def _invite(client, email="resend.me@eko.example", access="Viewer"):
    r = client.post(api("/workspace/members"), json={"email": email, "access": access})
    assert r.status_code == 201, r.text
    return r.json()


def _token(body):
    return body["inviteUrl"].split("#token=")[1]


def _preview(anon_client, token):
    return anon_client.post(api("/auth/invitations/preview"), json={"token": token}).status_code


@pytest.fixture
def smtp(client, monkeypatch):
    """SMTP 'configured' on this app; send_email records instead of connecting anywhere."""
    sent: list[dict] = []
    app = client.app
    app.state.settings = app.state.settings.model_copy(update={"smtp_host": "smtp.invalid", "smtp_from": "NADIA <no-reply@eko.example>"})
    monkeypatch.setattr(mailer, "send_email", lambda settings, **kw: sent.append(kw) or True)
    return sent


def test_without_smtp_the_link_is_returned_and_nothing_is_sent(client, monkeypatch):
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: pytest.fail("no SMTP: nothing may be sent"))
    body = _invite(client)
    assert body["emailSent"] is False and "/accept-invite#token=" in body["inviteUrl"]


def test_resend_replaces_the_token_so_the_old_link_stops_working(client, anon_client, db_session):
    first = _invite(client)
    old = _token(first)
    assert _preview(anon_client, old) == 200
    r = client.post(api(f"/workspace/members/{first['id']}/invitation"))
    assert r.status_code == 200, r.text
    new = _token(r.json())
    assert new != old
    assert _preview(anon_client, old) == 404  # AC-P2-4
    assert _preview(anon_client, new) == 200
    assert r.json()["status"] == "invited" and r.json()["emailSent"] is False
    assert db_session.execute(text("SELECT count(*) FROM activity_events WHERE title = 'Workspace Invitation Resent'")).scalar() == 1


def test_with_smtp_invite_and_resend_are_emailed_with_the_current_link(client, anon_client, smtp):
    first = _invite(client, email="mailed@eko.example")
    assert first["emailSent"] is True
    assert smtp[0]["to"] == "mailed@eko.example" and first["inviteUrl"] in smtp[0]["text"] and first["inviteUrl"] in smtp[0]["html_body"]
    again = client.post(api(f"/workspace/members/{first['id']}/invitation")).json()
    assert again["emailSent"] is True and len(smtp) == 2
    assert again["inviteUrl"] in smtp[1]["text"] and first["inviteUrl"] not in smtp[1]["text"]
    assert _preview(anon_client, _token(first)) == 404 and _preview(anon_client, _token(again)) == 200


def test_a_failed_send_is_reported_and_the_link_still_works(client, anon_client, monkeypatch):
    client.app.state.settings = client.app.state.settings.model_copy(update={"smtp_host": "smtp.invalid", "smtp_from": "no-reply@eko.example"})
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: False)
    body = _invite(client, email="bounce@eko.example")
    assert body["emailSent"] is False
    assert _preview(anon_client, _token(body)) == 200


def test_resend_rules(client, viewer_client):
    member = _invite(client, email="rules@eko.example")
    # A Viewer cannot manage the team.
    assert viewer_client.post(api(f"/workspace/members/{member['id']}/invitation")).status_code == 403
    # An active member has no invitation to resend.
    active = next(m for m in client.get(api("/workspace/members")).json() if m["status"] == "active" and m["access"] != "Owner")
    assert client.post(api(f"/workspace/members/{active['id']}/invitation")).status_code == 409
    assert client.post(api("/workspace/members/usr-doesnotexist/invitation")).status_code == 404


def test_resend_is_workspace_scoped(client, client_as, connection):
    """A member of another workspace is not found from this one."""
    from sqlalchemy.orm import Session

    from app.models import TeamMember, Workspace

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(Workspace(id="ws_other_b9", name="Other B9", plan="Starter", timezone="UTC", currency="INR", reporting_start=date(2026, 9, 1),
                        reporting_end=date(2026, 9, 30), reporting_label="Sep", baseline_start=date(2026, 8, 1), baseline_end=date(2026, 8, 31),
                        baseline_label="Aug", last_synced_label="never"))
        s.flush()
        s.add(TeamMember(id="usr-other-b9", workspace_id="ws_other_b9", name="Other", email="other.b9@eko.example", role="x",
                         access="Viewer", status="invited", last_active_label="Invite pending", position=1))
        s.commit()
    assert client.post(api("/workspace/members/usr-other-b9/invitation")).status_code == 404
