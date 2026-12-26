"""X-11 preparation: the signed-callback report is read-only and prints no identifiers (synthetic rows only)."""

from datetime import UTC, datetime, timedelta

from app.models import InstagramDataDeletionRequest
from app.models.credentials import CredentialRevocation
from scripts.signed_callback_report import report
from tests.conftest import DEV_WORKSPACE

SINCE = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
CODE = "synthcode" * 3
HASH = "f" * 64


def _rows(db):
    db.add(InstagramDataDeletionRequest(confirmation_code=CODE, provider_user_hash=HASH, requested_at=SINCE + timedelta(minutes=1),
                                        connections_affected=0, provider="facebook", state="pending"))
    db.add(InstagramDataDeletionRequest(confirmation_code="old" + CODE, provider_user_hash=HASH, requested_at=SINCE - timedelta(days=1),
                                        connections_affected=2, provider="instagram", state="completed"))
    db.add(CredentialRevocation(id="rev_x11_synth01", workspace_id=DEV_WORKSPACE, connection_kind="facebook_business", connection_id="c",
                                connection_label="Synthetic Business label", contract="business_integration", state="confirmed",
                                reason="deauthorization_callback", created_at=SINCE + timedelta(minutes=2)))
    db.flush()


def test_report_lists_callbacks_since_the_time_without_identifiers(db_session):
    _rows(db_session)
    lines = report(db_session, SINCE)
    text = "\n".join(lines)
    assert len(lines) == 2  # the older receipt is outside the period
    assert lines[0].startswith("data_deletion") and "app=facebook" in lines[0] and "unmatched" in lines[0] and "state=pending" in lines[0]
    assert lines[1].startswith("deauthorize") and "matched" in lines[1] and "contract=business_integration" in lines[1]
    for secret in (CODE, HASH, DEV_WORKSPACE, "Synthetic Business label"):
        assert secret not in text
    assert not db_session.new and not db_session.dirty  # nothing written by the report


def test_report_filters_by_provider_and_says_when_nothing_was_recorded(db_session):
    _rows(db_session)
    assert report(db_session, SINCE, "instagram")[0].startswith("none")
    assert all("app=facebook" in line for line in report(db_session, SINCE, "facebook"))
    assert report(db_session, SINCE + timedelta(days=1))[0].startswith("none")
