"""P2-1 — Settings → Data sync and Settings → AI take effect (AC-P2-1: a test per setting that remains active).

* ``sync.enabled`` / ``sync.intervalHours``: the Instagram scheduler and the sync status read them; the server's
  ``INSTAGRAM_SYNC_INTERVAL_MINUTES`` stays the floor.
* ``ai.enabled`` / ``ai.categories.{campaignDiagnostics,sentiment,leadAttribution}``: AI jobs (manual and scheduled)
  and every gateway call respect them. The settings nothing reads yet are listed in ``NOT_APPLIED``.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai.errors import AIDisabledError
from app.ai.schemas import InsightBatch
from app.ai.service import AIGateway
from app.models import WorkspaceSettings
from app.models.enums import AIJobKind
from app.services.common import utcnow
from app.services.instagram import jobs as ig_jobs
from app.services.intelligence import jobs as ai_jobs
from app.services.workspace_prefs import NOT_APPLIED, ai_switched_off_reason

from .conftest import DEV_WORKSPACE, api
from .test_ai import FakeProvider, ai_app, ai_client  # noqa: F401 — fixtures
from .test_instagram import FERNET_KEY, connect, ig_app, ig_client_as, meta, owner, run_job  # noqa: F401 — fixtures

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def set_section(connection, section: str, **changes) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        row = s.scalar(select(WorkspaceSettings).where(WorkspaceSettings.workspace_id == DEV_WORKSPACE))
        value = {**getattr(row, section)}
        for key, val in changes.items():
            if "__" in key:
                outer, inner = key.split("__")
                value[outer] = {**value.get(outer, {}), inner: val}
            else:
                value[key] = val
        s.execute(update(WorkspaceSettings).where(WorkspaceSettings.workspace_id == DEV_WORKSPACE).values({section: value}))
        s.commit()


def last_attempt(connection, minutes_ago: int) -> None:
    from app.models import InstagramConnection
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(InstagramConnection).values(last_sync_attempt_at=utcnow() - timedelta(minutes=minutes_ago)))
        s.commit()


def scheduled(client) -> int:
    with client.app.state.session_factory() as db:
        return ig_jobs.schedule_due_syncs(db, client.app.state.settings, client.app.state.job_dispatcher)


@pytest.mark.usefixtures("live_dev_workspace")
def test_sync_switch_and_interval_drive_the_scheduler(owner, connection, meta):
    account = connect(owner)
    run_job(owner.app, owner.post(api(f"/integrations/instagram/accounts/{account}/sync")).json()["job"]["id"])
    floor = owner.app.state.settings.instagram_sync_interval_minutes  # 360

    set_section(connection, "sync", enabled=False)  # switched off: never scheduled, however overdue
    last_attempt(connection, 10 * 24 * 60)
    assert scheduled(owner) == 0

    set_section(connection, "sync", enabled=True, intervalHours=24)  # slower than the floor: waits a full day
    last_attempt(connection, floor + 1)
    assert scheduled(owner) == 0
    last_attempt(connection, 24 * 60 + 1)
    assert scheduled(owner) == 1


@pytest.mark.usefixtures("live_dev_workspace")
def test_the_server_floor_wins_over_a_faster_interval_and_status_shows_the_workspace_interval(ig_client_as, connection, meta):
    client = ig_client_as("usr-mansi", redis_url="redis://localhost:6379/0", instagram_sync_interval_minutes=12 * 60)
    account = connect(client)
    run_job(client.app, client.get(api(f"/integrations/instagram/accounts/{account}/sync-status")).json()["currentJob"]["id"])
    set_section(connection, "sync", enabled=True, intervalHours=6)  # 6 h asked, 12 h floor
    last_attempt(connection, 6 * 60 + 1)
    assert scheduled(client) == 0

    set_section(connection, "sync", intervalHours=24)
    last_attempt(connection, 0)
    status = client.get(api(f"/integrations/instagram/accounts/{account}/sync-status")).json()
    next_at = datetime.fromisoformat(status["nextScheduledAt"].replace("Z", "+00:00"))
    assert timedelta(hours=23, minutes=59) < next_at - utcnow() <= timedelta(hours=24)

    set_section(connection, "sync", enabled=False)
    assert client.get(api(f"/integrations/instagram/accounts/{account}/sync-status")).json()["nextScheduledAt"] is None


def test_ai_switch_blocks_jobs_and_every_gateway_call(ai_client, connection):
    owner = ai_client()
    set_section(connection, "ai", enabled=False)
    refused = owner.post(api("/ai/comments/classify"), json={"source": "workspace"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "ai_switched_off"
    assert "Settings → AI" in refused.json()["error"]["message"]
    provider = FakeProvider([{"insights": []}])
    with owner.app.state.session_factory() as db:
        with pytest.raises(AIDisabledError, match="switched off for this workspace"):
            AIGateway(owner.app.state.settings, db, DEV_WORKSPACE, provider=provider).generate(
                task="insights", prompt_version="v1", system="s", user="u", schema=InsightBatch, data_class="business")
        assert ai_jobs.schedule_insights(db, owner.app.state.settings.model_copy(update={"ai_scheduled_insights_enabled": True}),
                                         owner.app.state.job_dispatcher) == 0
    assert provider.calls == []  # nothing left the server

    set_section(connection, "ai", enabled=True)
    assert owner.post(api("/ai/comments/classify"), json={"source": "workspace"}).status_code == 202


@pytest.mark.parametrize(("category", "kind"), [
    ("campaignDiagnostics", AIJobKind.insights), ("sentiment", AIJobKind.comment_classification),
    ("leadAttribution", AIJobKind.lead_summary),
])
def test_each_ai_category_switches_its_own_job_only(ai_client, connection, category, kind):
    owner = ai_client()
    set_section(connection, "ai", enabled=True, **{f"categories__{category}": False})
    with owner.app.state.session_factory() as db:
        reasons = {k: ai_switched_off_reason(db, DEV_WORKSPACE, k) for k in AIJobKind}
        with pytest.raises(ai_jobs.AISwitchedOffApiError):
            ai_jobs.enqueue(db, owner.app.state.settings, workspace_id=DEV_WORKSPACE, kind=kind, params={},
                            idempotency_key=f"p2-1:{kind}", member_id=None)
    assert reasons[kind] and "switched off" in reasons[kind]
    assert [k for k, r in reasons.items() if r] == [kind]


def test_settings_that_nothing_reads_yet_are_declared():
    assert set(NOT_APPLIED) == {
        "sync.offsetMinute", "sync.streams", "sync.retentionDays", "sync.autoRetry",
        "ai.categories.fatigueAlerts", "ai.confidenceThreshold", "ai.minSampleSize",
    }
