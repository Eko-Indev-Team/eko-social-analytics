"""Forgot password: no account enumeration, 30-minute single-use links, older links invalidated, sessions revoked,
rate limits, and the development-only log of the link when SMTP is not configured."""

from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.core.security import token_digest
from app.models import ActivityEvent, AuthSession, PasswordResetToken, User
from app.services import mailer
from app.services.common import utcnow

from .conftest import TEST_PASSWORD, UNREACHABLE_DB, api, make_settings

OWNER_ID = "usr_test_usr-mansi"
NEW_PASSWORD = "Fresh-Lantern-Orbit-7319"


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    """Captures reset emails instead of sending them."""
    outbox: list[dict] = []
    monkeypatch.setattr("app.api.routes.auth.deliver_password_reset", lambda settings, *, to, link: outbox.append({"to": to, "link": link}))
    return outbox


def token_of(mail: dict) -> str:
    return parse_qs(urlparse(mail["link"]).query)["token"][0]


def forgot(client, email):
    return client.post(api("/auth/password/forgot"), json={"email": email})


def reset(client, token, password=NEW_PASSWORD):
    return client.post(api("/auth/password/reset"), json={"token": token, "newPassword": password})


def owner_email(db_session) -> str:
    return db_session.get(User, OWNER_ID).email


def test_same_answer_whether_or_not_the_account_exists(anon_client, db_session, sent):
    known = forgot(anon_client, owner_email(db_session))
    unknown = forgot(anon_client, "nobody.here@eko.example")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() and "If an account exists" in known.json()["message"]
    assert len(sent) == 1 and sent[0]["to"] == owner_email(db_session)
    assert sent[0]["link"].startswith("http://localhost:5173/reset-password?token=")
    row = db_session.scalar(select(PasswordResetToken).where(PasswordResetToken.user_id == OWNER_ID))
    token = token_of(sent[0])
    assert row.token_hash == token_digest(token) and token not in row.token_hash  # only the hash is stored
    assert timedelta(minutes=29) < row.expires_at - row.created_at <= timedelta(minutes=30)


def test_reset_sets_the_password_revokes_sessions_and_does_not_sign_in(client, anon_client, db_session, sent):
    assert client.get(api("/auth/me")).status_code == 200  # an existing session of the owner
    forgot(anon_client, owner_email(db_session))
    token = token_of(sent[0])
    assert anon_client.post(api("/auth/password/reset/check"), json={"token": token}).json() == {"valid": True}

    response = reset(anon_client, token)
    assert response.status_code == 200, response.text
    assert "set-cookie" not in response.headers  # not signed in automatically
    assert client.get(api("/auth/me")).status_code == 401  # every session revoked
    db_session.expire_all()
    assert db_session.scalar(select(AuthSession).where(AuthSession.user_id == OWNER_ID, AuthSession.revoked_at.is_(None))) is None
    assert db_session.scalar(select(ActivityEvent).where(ActivityEvent.title == "Password Reset")) is not None

    login = lambda pw: anon_client.post(api("/auth/login"), json={"email": owner_email(db_session), "password": pw})  # noqa: E731
    assert login(TEST_PASSWORD).status_code == 401
    assert login(NEW_PASSWORD).status_code == 200


def test_link_works_only_once(anon_client, db_session, sent):
    forgot(anon_client, owner_email(db_session))
    token = token_of(sent[0])
    assert reset(anon_client, token).status_code == 200
    again = reset(anon_client, token, "Another-Quiet-Harbor-5521")
    assert again.status_code == 400 and again.json()["error"]["code"] == "reset_token_invalid"
    assert anon_client.post(api("/auth/password/reset/check"), json={"token": token}).json() == {"valid": False}


def test_expired_link_is_rejected(anon_client, db_session, sent):
    forgot(anon_client, owner_email(db_session))
    row = db_session.scalar(select(PasswordResetToken).where(PasswordResetToken.user_id == OWNER_ID))
    row.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()
    token = token_of(sent[0])
    assert anon_client.post(api("/auth/password/reset/check"), json={"token": token}).json() == {"valid": False}
    assert reset(anon_client, token).status_code == 400


def test_new_request_invalidates_older_links(anon_client, db_session, sent):
    forgot(anon_client, owner_email(db_session))
    forgot(anon_client, owner_email(db_session))
    first, second = token_of(sent[0]), token_of(sent[1])
    assert reset(anon_client, first).status_code == 400
    assert reset(anon_client, second).status_code == 200


def test_weak_password_is_refused_without_burning_the_link(anon_client, db_session, sent):
    forgot(anon_client, owner_email(db_session))
    token = token_of(sent[0])
    weak = reset(anon_client, token, "short")
    assert weak.status_code == 422 and weak.json()["error"]["details"]["field"] == "newPassword"
    assert reset(anon_client, token).status_code == 200


def test_unknown_token_is_rejected(anon_client):
    assert reset(anon_client, "x" * 43).status_code == 400


def test_rate_limited_per_email(anon_client, db_session, sent):
    email = owner_email(db_session)
    statuses = [forgot(anon_client, email).status_code for _ in range(4)]
    assert statuses == [202, 202, 202, 429] and len(sent) == 3
    # Unknown addresses are limited the same way (no enumeration through the limiter).
    assert [forgot(anon_client, "ghost@eko.example").status_code for _ in range(4)][-1] == 429


def test_rate_limited_per_ip(connection, db_url, sent):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.main import create_app

    app = create_app(make_settings(db_url, password_reset_per_ip_per_hour=2))
    app.state.session_factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False)
    with TestClient(app) as c:
        assert [forgot(c, f"person{i}@eko.example").status_code for i in range(3)] == [202, 202, 429]


# ------------------------------------------------------------------------------------- email delivery
def test_dev_logs_the_link_when_smtp_is_missing(caplog):
    settings = make_settings(UNREACHABLE_DB).model_copy(update={"app_env": "development"})
    with caplog.at_level(logging.WARNING, logger="socialboard.mail"):
        assert mailer.deliver_password_reset(settings, to="a@eko.example", link="http://localhost:5173/reset-password?token=SECRET123") is False
    assert "DEV ONLY" in caplog.text and "SECRET123" in caplog.text


def test_production_never_logs_the_link(caplog):
    settings = make_settings(UNREACHABLE_DB).model_copy(update={"app_env": "production"})
    with caplog.at_level(logging.DEBUG):
        assert mailer.deliver_password_reset(settings, to="a@eko.example", link="https://app.example/reset-password?token=SECRET123") is False
    assert "SECRET123" not in caplog.text and "not configured" in caplog.text


def test_sends_plain_and_html_mail_over_smtp(monkeypatch):
    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            self.calls = [("connect", host, port)]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context):
            sent_messages.append("starttls")

        def login(self, user, password):
            sent_messages.append(("login", user))

        def send_message(self, message):
            sent_messages.append(message)

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    settings = make_settings(UNREACHABLE_DB, smtp_host="smtp.example.test", smtp_username="mailer@eko.example",
                             smtp_password="fake-smtp-password", smtp_from="SocialBoard <no-reply@eko.example>")
    assert mailer.deliver_password_reset(settings, to="a@eko.example", link="https://app.example/reset-password?token=T0K3N")
    assert sent_messages[0] == "starttls" and sent_messages[1] == ("login", "mailer@eko.example")
    message = sent_messages[2]
    assert message["To"] == "a@eko.example" and "no-reply@eko.example" in message["From"]
    plain, html = (part.get_content() for part in message.iter_parts())
    assert "T0K3N" in plain and "30 minutes" in plain and "T0K3N" in html and "<a href=" in html
