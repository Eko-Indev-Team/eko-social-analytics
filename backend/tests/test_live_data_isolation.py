"""P0-4 / X-9: seeded demonstration data is never presented as live data.

The mode of a workspace is the server's ``workspaces.is_demo``; the ORM layer (``app/core/tenancy.py``) hides every
``is_demo`` row from a live workspace. The worst real case is simulated here: a database that was seeded and is then
used for real work. The seeded workspace is switched to live, its Owner membership and settings become real rows,
and every other seeded row stays ``is_demo``. No such row may appear in any GET response (AC-P0-4a).

Synthetic data only; Meta is never called.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from sqlalchemy import String, select, text, update
from sqlalchemy.orm import Session

from app.models import Base, TeamMember, Workspace, WorkspaceSettings
from app.models.base import DemoMixin, WorkspaceOwned

from starlette.testclient import TestClient

from .conftest import DEV_WORKSPACE, api, make_app, sign_in
from .test_isolation import OTHER, other_workspace  # noqa: F401  (shared second-tenant fixture)

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

OWNER_MEMBER = "usr-mansi"


def demo_ids(connection, workspace_id: str = DEV_WORKSPACE) -> set[str]:
    """Every string primary key of an is_demo row in the workspace (ids short enough to be generic are skipped)."""
    ids: set[str] = set()
    with Session(bind=connection) as s:
        for mapper in Base.registry.mappers:
            cls = mapper.class_
            if not (issubclass(cls, DemoMixin) and issubclass(cls, WorkspaceOwned)):
                continue
            for col in mapper.primary_key:
                if isinstance(col.type, String):
                    rows = s.execute(select(col).where(cls.is_demo.is_(True), cls.workspace_id == workspace_id)).scalars()
                    ids.update(v for v in rows if isinstance(v, str) and len(v) >= 6)
    ids.discard(workspace_id)
    ids.discard(OWNER_MEMBER)
    return ids


def make_live(connection, workspace_id: str = DEV_WORKSPACE, real_members: tuple[str, ...] = (OWNER_MEMBER,)) -> None:
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.execute(update(Workspace).where(Workspace.id == workspace_id).values(is_demo=False))
        s.execute(update(TeamMember).where(TeamMember.id.in_(real_members)).values(is_demo=False))
        s.execute(update(WorkspaceSettings).where(WorkspaceSettings.workspace_id == workspace_id).values(is_demo=False))
        s.commit()


def strings_in(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings_in(v)


def get_routes(app) -> list[str]:
    """Every GET path under the API prefix, from the OpenAPI schema (included routers are nested, not flattened)."""
    prefix = app.state.settings.api_prefix
    return sorted(path for path, ops in app.openapi()["paths"].items() if "get" in ops and path.startswith(prefix))


NOT_CONFIGURED_CODES = {"integration_disabled", "not_configured", "ads_not_configured", "ai_disabled"}

PARAM = re.compile(r"{([^}:]+)(?::[^}]+)?}")


def fill(path: str, sample: dict[str, str]) -> str:
    return PARAM.sub(lambda m: sample.get(m.group(1), "zz-unknown-id"), path)


def demo_sample(connection) -> dict[str, str]:
    """One real demo id per common path parameter, so detail routes are probed with ids that exist as demo rows."""
    from app.models import Campaign, Comment, ContentItem, Insight, InstagramAccount, Lead, Notification, Report

    with Session(bind=connection) as s:
        def first(cls):
            return s.scalar(select(cls.id).where(cls.is_demo.is_(True), cls.workspace_id == DEV_WORKSPACE).order_by(cls.id).limit(1))

        account, campaign, content = first(InstagramAccount), first(Campaign), first(ContentItem)
        comment, lead, insight, report, notification = first(Comment), first(Lead), first(Insight), first(Report), first(Notification)
    return {"account_id": account, "accountId": account, "campaign_id": campaign, "campaignId": campaign, "content_id": content,
            "contentId": content, "comment_id": comment, "commentId": comment, "lead_id": lead, "leadId": lead, "insight_id": insight,
            "insightId": insight, "report_id": report, "reportId": report, "notification_id": notification, "id": campaign}


def probe(client, connection) -> tuple[list[str], list[str]]:
    ids = demo_ids(connection)
    sample = demo_sample(connection)
    leaks, errors = [], []
    for path in get_routes(client.app):
        url = fill(path, sample)
        response = client.get(url)
        is_json = "json" in response.headers.get("content-type", "")
        if response.status_code >= 500:
            # A deliberate "integration not configured" 503 is an honest answer, not a failure (and carries no data).
            code = response.json().get("error", {}).get("code") if is_json else None
            if not (response.status_code == 503 and code in NOT_CONFIGURED_CODES):
                errors.append(f"{response.status_code} {path}")
            continue
        body_strings = list(strings_in(response.json())) if is_json else [response.text]
        # A 404 names the id that was asked for: an id taken from the request URL is not a leak.
        candidates = {i for i in ids if i not in url}
        found = sorted({i for i in candidates for text in body_strings if i == text or (len(i) >= 10 and i in text)})
        if found:
            leaks.append(f"{path}: {found[:5]}")
    return leaks, errors


# --------------------------------------------------------------------------------------------- AC-P0-4a
def test_no_get_route_returns_a_demo_row_in_a_live_workspace(client, connection):
    assert len(demo_ids(connection)) > 100  # the seed is present: the probe is meaningful
    assert len(get_routes(client.app)) > 100  # every GET route is probed, not a vacuous subset
    make_live(connection)
    leaks, errors = probe(client, connection)
    assert errors == []
    assert leaks == []


def test_the_probe_detects_demo_rows_when_the_workspace_is_a_demo_workspace(client, connection):
    """Control: the same probe on the (unchanged) demo workspace does find demo rows, so a clean live run means something."""
    leaks, errors = probe(client, connection)
    assert errors == []
    assert len(leaks) > 20


# ------------------------------------------------------------------------------- live, nothing connected
SEEDED_ONLY_VIEWS = ["/accounts/summary", "/accounts/connect/reference", "/meta/scopes", "/audience/summary", "/audience/intelligence",
                     "/comments/summary", "/leads/summary", "/dashboard/executive-brief", "/insights/overview", "/reports/reference"]


def test_live_workspace_without_connections_is_honestly_empty(client, connection):
    make_live(connection)
    me = client.get(api("/auth/me")).json()
    assert me["workspace"]["isDemo"] is False and client.get(api("/workspace")).json()["isDemo"] is False

    assert client.get(api("/connections")).json() == {"connections": [], "connected": 0, "synced": 0}
    synced = client.post(api("/connections/sync-all"))
    assert synced.status_code == 202
    assert synced.json() | {} == {"queued": [], "skipped": [], "queuedCount": 0, "total": 0, "noConnections": True}

    for path in SEEDED_ONLY_VIEWS:  # sample-only views refuse instead of showing sample figures
        response = client.get(api(path))
        assert response.status_code == 409, path
        assert response.json()["error"]["code"] == "data_unavailable" and response.json()["error"]["details"]["view"], path

    for path in ["/campaigns", "/content", "/comments", "/insights", "/reports", "/accounts", "/notifications"]:
        body = client.get(api(path)).json()
        rows = body["items"] if isinstance(body, dict) and "items" in body else body
        assert rows == [], path


def test_live_dashboard_keeps_missing_apart_from_zero(client, connection):
    make_live(connection)
    assert client.get(api("/dashboard/summary")).status_code == 409  # Unit 11: legacy sample summary refused when live
    body = client.get(api("/dashboard/metrics")).json()
    # Nothing connected or synced: no source, so no reach, followers, views or spend at all (never a 0 standing in for them).
    assert body["sources"] == [] and body["organic"] == [] and body["ads"] == []
    # Leads are NADIA's own records: the workspace genuinely has none, so 0 is the true (reported) value.
    leads = body["leads"]
    assert leads["total"]["value"] == 0 and leads["total"]["status"] == "reported"
    assert leads["stronglyQualified"]["value"] == 0 and leads["totalIsUpperBound"] is False

    activity = client.get(api("/activity/summary")).json()
    assert activity["total"] == 0 and activity["previousPeriodTotal"] == 0
    assert activity["pipelineHealth"] is None  # no automated run: unknown, not "100% healthy"


# ------------------------------------------------------------------------- live, connected, not synced
def add_live_connections(connection, workspace_id: str = DEV_WORKSPACE) -> tuple[str, str]:
    from datetime import datetime, timezone

    from app.models import FacebookPage, InstagramConnection

    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        s.add(InstagramConnection(id="igc_live0001", workspace_id=workspace_id, ig_user_id="17840000000000001", username="real_brand",
                                  status="connected", granted_scopes=["instagram_business_basic"], connected_at=now))
        s.add(FacebookPage(id="fbpg_live0001", workspace_id=workspace_id, page_id="100000000000001", name="Real Page", status="connected",
                           connected_at=now))
        s.commit()
    return "igc_live0001", "fbpg_live0001"


def test_live_connections_without_data_report_sync_pending_and_queue_a_real_sync(connection, db_url):
    from .test_instagram import ig_settings

    app = make_app(connection, db_url)
    app.state.settings = ig_settings(db_url)  # Instagram configured (synthetic credentials); Facebook not configured
    dispatched: list[tuple[str, float]] = []
    app.state.job_dispatcher = lambda job_id, countdown=0.0: dispatched.append((job_id, countdown))
    make_live(connection)
    ig_id, fb_id = add_live_connections(connection)
    with TestClient(app) as raw:
        live = sign_in(app, raw, connection, user_id="usr_test_usr-mansi")
        status = live.get(api("/connections")).json()
        assert status["connected"] == 2 and status["synced"] == 0  # connected, first sync pending
        assert {c["id"] for c in status["connections"]} == {ig_id, fb_id}

        result = live.post(api("/connections/sync-all"))
        assert result.status_code == 202, result.text
        body = result.json()
        assert body["noConnections"] is False and body["total"] == 2 and body["queuedCount"] == 1
        assert [q["id"] for q in body["queued"]] == [ig_id]
        assert body["skipped"] == [{"platform": "facebook", "id": fb_id, "name": "Real Page", "reason": "integration_not_configured"}]
        assert dispatched == [(body["queued"][0]["jobId"], 0.0)]  # a real job row, handed to the worker
        assert "acc-ekoindia" not in result.text  # sample accounts are never synced

        for path in SEEDED_ONLY_VIEWS:  # still no sample figures once something is connected
            assert live.get(api(path)).status_code == 409, path


def test_sync_all_needs_account_management_permission(viewer_client):
    assert viewer_client.post(api("/connections/sync-all")).status_code == 403


# ------------------------------------------------------------------------------- live, genuine records
def test_live_workspace_shows_its_own_records_and_counts_only_them(client, connection):
    from sqlalchemy import func

    from app.models import ActivityEvent, Campaign

    make_live(connection)
    created = client.post(api("/campaigns"), json={"name": "Real October drive", "objective": "Lead Generation", "status": "draft", "platform": "facebook"})
    assert created.status_code == 201, created.text
    campaign_id = created.json()["id"]
    assert [c["id"] for c in client.get(api("/campaigns")).json()] == [campaign_id]
    assert client.get(api(f"/campaigns/{campaign_id}")).status_code == 200

    with Session(bind=connection) as s:  # ground truth, read without any tenant filter
        real_events = s.scalar(select(func.count()).select_from(ActivityEvent).where(
            ActivityEvent.workspace_id == DEV_WORKSPACE, ActivityEvent.is_demo.is_(False)))
        demo_events = s.scalar(select(func.count()).select_from(ActivityEvent).where(
            ActivityEvent.workspace_id == DEV_WORKSPACE, ActivityEvent.is_demo.is_(True)))
        demo_campaigns = s.scalar(select(func.count()).select_from(Campaign).where(Campaign.is_demo.is_(True)))
    assert demo_events > 100 and demo_campaigns > 0  # the seeded rows are still there, untouched
    listed = client.get(api("/activity")).json()
    entries = listed["items"] if isinstance(listed, dict) else listed
    assert len(entries) == real_events and all(not e["id"].startswith("EVT_0") for e in entries)
    assert client.get(api("/activity/summary")).json()["total"] <= real_events


# ------------------------------------------------------------------------------------ demo workspace
def test_demo_workspace_keeps_every_seeded_view(client):
    assert client.get(api("/auth/me")).json()["workspace"]["isDemo"] is True
    for path in SEEDED_ONLY_VIEWS:
        assert client.get(api(path)).status_code == 200, path
    assert len(client.get(api("/campaigns")).json()) > 0
    assert client.get(api("/activity/summary")).json()["total"] > 100
    assert client.get(api("/accounts/acc-ekoindia")).status_code == 200


# ------------------------------------------------------------------------------------ cross-workspace
def test_aggregates_and_lists_never_cross_workspaces(other_workspace, client, client_as):
    bob = client_as("mem-bob", workspace_id=OTHER, user_id="usr_bob")  # Other Co: a live workspace with one row of each kind
    assert bob.get(api("/auth/me")).json()["workspace"]["isDemo"] is False
    summary = bob.get(api("/activity/summary")).json()
    assert summary["total"] == 1 and summary["operator"] == 1  # EVT_OTHER only (was: every workspace's events)
    assert [c["id"] for c in bob.get(api("/campaigns")).json()] == ["cmp-other"]
    for path in SEEDED_ONLY_VIEWS:
        assert bob.get(api(path)).status_code == 409, path

    mansi_campaigns = {c["id"] for c in client.get(api("/campaigns")).json()}
    assert "cmp-other" not in mansi_campaigns and mansi_campaigns
    mansi_activity = client.get(api("/activity")).json()
    entries = mansi_activity["items"] if isinstance(mansi_activity, dict) else mansi_activity
    assert "EVT_OTHER" not in {e["id"] for e in entries}
    # Ids of the other tenant are not reachable by guessing either.
    assert client.get(api("/campaigns/cmp-other")).status_code == 404
    assert bob.get(api(f"/campaigns/{sorted(mansi_campaigns)[0]}")).status_code == 404


def test_switching_between_a_demo_and_a_live_workspace(other_workspace, client, client_as):
    """A session belongs to one workspace; moving to another is a new session. Each answer follows the session's mode,
    request after request, in either order (no state carried from the previous workspace)."""
    bob = client_as("mem-bob", workspace_id=OTHER, user_id="usr_bob")
    for _ in range(2):
        assert client.get(api("/auth/me")).json()["workspace"]["isDemo"] is True
        assert client.get(api("/audience/summary")).status_code == 200
        assert bob.get(api("/auth/me")).json()["workspace"]["isDemo"] is False
        assert bob.get(api("/audience/summary")).status_code == 409
    tampered = client_as("mem-bob", workspace_id=DEV_WORKSPACE, user_id="usr_bob")  # no membership in the demo workspace
    assert tampered.get(api("/campaigns")).status_code in (401, 403)


def test_bare_count_aggregates_are_scoped_to_the_bound_workspace(connection):
    """Regression (pre-existing leak found in this unit): ``select(func.count()).where(Model.col …)`` names no entity in its
    columns, so SQLAlchemy's loader criteria did not apply and the count covered every workspace and every demo row."""
    from sqlalchemy import func

    from app.core.tenancy import bind_workspace
    from app.models import ActivityEvent

    with Session(bind=connection) as s:
        total_everywhere = s.scalar(select(func.count()).select_from(ActivityEvent))
        assert total_everywhere > 100
        bind_workspace(s, "ws-does-not-exist")
        assert s.scalar(select(func.count()).where(ActivityEvent.occurred_at.is_not(None))) == 0
        assert s.scalar(select(func.count().filter(ActivityEvent.outcome == "failed"))) == 0
        assert s.scalar(select(func.count()).select_from(ActivityEvent.__table__)) == 0  # Core table too
        assert s.scalar(select(func.count()).select_from(ActivityEvent)) == 0


def test_no_service_builds_an_unscoped_bare_count():
    """Static guard: every ``select(func.count()…)`` whose columns name no entity also says ``.select_from(Model)``."""
    import ast
    from pathlib import Path

    def bare(node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "filter":
            node = node.func.value
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "count"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "func" and not node.args)

    root = Path(__file__).resolve().parents[1] / "app"
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "select" and node.args
                    and all(bare(a) for a in node.args)):
                continue
            current, scoped = node, False
            while isinstance(parents.get(current), ast.Attribute):
                attribute = parents[current]
                if attribute.attr == "select_from":
                    scoped = True
                    break
                current = parents.get(attribute)
                if not isinstance(current, ast.Call):
                    break
            if not scoped:
                offenders.append(f"{path.relative_to(root)}:{node.lineno}")
    assert offenders == []


# --------------------------------------------------------------------------------- write / job guards
def test_a_live_workspace_cannot_receive_a_demo_row(connection):
    from app.core.tenancy import CrossTenantWriteError, bind_workspace
    from app.models import Campaign

    make_live(connection)
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        s.add(Campaign(id="cmp-fake-demo", workspace_id=DEV_WORKSPACE, code="#CAM-0001", name="Planted sample", objective="Leads",
                       focus="x", status="draft", owner="x", target_regions=[], hashtags=[], is_demo=True))
        with pytest.raises(CrossTenantWriteError):
            s.flush()


def test_background_jobs_bound_to_a_live_workspace_see_no_demo_rows(connection):
    from app.core.tenancy import bind_workspace, workspace_is_demo
    from app.models import Campaign, ContentItem, Lead

    with Session(bind=connection) as s:
        bind_workspace(s, DEV_WORKSPACE)
        assert workspace_is_demo(s) is True and s.scalars(select(Campaign)).first() is not None
    make_live(connection)
    with Session(bind=connection) as s:  # what a worker or agent does: bind, then query
        bind_workspace(s, DEV_WORKSPACE)
        assert workspace_is_demo(s) is False
        for model in (Campaign, ContentItem, Lead):
            assert s.scalars(select(model)).all() == [], model.__name__


def test_an_unknown_workspace_is_treated_as_live(connection):
    from app.core.tenancy import bind_workspace, workspace_is_demo

    with Session(bind=connection) as s:
        bind_workspace(s, "ws-does-not-exist")
        assert workspace_is_demo(s) is False  # fail closed


# ------------------------------------------------------------------------------- reports and exports
def test_live_reports_and_exports_hold_no_sample_figures(client, connection):
    make_live(connection)
    sample = demo_sample(connection)
    assert client.get(api("/reports")).json() == []
    assert client.get(api(f"/reports/{sample['report_id']}")).status_code == 404
    assert client.get(api("/reports/reference")).status_code == 409
    export = client.get(api("/ads/export.xlsx"))  # no ad leads of its own: says so, never a sample workbook
    assert export.status_code == 404 and export.json()["error"]["code"] == "no_leads", export.text


# ------------------------------------------------------------------------------------------- no 501
def test_no_route_declares_or_returns_501(client):
    schema = client.app.openapi()
    declared = [f"{method.upper()} {path}" for path, ops in schema["paths"].items() for method, op in ops.items()
                if isinstance(op, dict) and "501" in op.get("responses", {})]
    assert declared == []
    for method, path in [("post", "/accounts/acc-ekoindia/sync"), ("delete", "/accounts/acc-ekoindia")]:
        assert getattr(client, method)(api(path)).status_code == 409


# ------------------------------------------------------------------- query shapes (pre-commit security review)
def test_every_query_shape_is_scoped_to_the_bound_workspace(other_workspace, connection):
    """Joins, aliases, subqueries, EXISTS, unions, Core tables and bulk DML, bound to Other Co (live, one row of each
    kind) while the demo workspace holds the seeded rows. Before the review, a bare count nested in a subquery counted
    every workspace, ``exists()`` answered for other workspaces' rows, and a Core-table UPDATE changed them."""
    from sqlalchemy import delete, exists, func, union_all, update
    from sqlalchemy.orm import aliased

    from app.core.tenancy import bind_workspace
    from app.models import ActivityEvent, Campaign, ContentItem, Lead

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, OTHER)
        alias = aliased(Campaign)
        assert s.scalars(select(Campaign.id)).all() == ["cmp-other"]
        assert s.scalars(select(alias.id)).all() == ["cmp-other"]
        assert s.execute(select(Lead.id, Campaign.id).join(Campaign, Lead.campaign_id == Campaign.id)).all() == [("lead-other", "cmp-other")]
        assert s.execute(select(Campaign.id, func.count(Lead.id)).outerjoin(Lead, Lead.campaign_id == Campaign.id)
                         .group_by(Campaign.id)).all() == [("cmp-other", 1)]
        assert s.execute(select(Campaign.id, Lead.id).where(Lead.campaign_id == Campaign.id)).all() == [("cmp-other", "lead-other")]
        assert s.scalar(select(func.count()).where(Campaign.status.is_not(None))) == 1
        assert s.scalar(select(select(func.count()).where(Campaign.status.is_not(None)).scalar_subquery())) == 1
        assert s.scalars(select(Lead.id).where(Lead.campaign_id.in_(select(Campaign.id)))).all() == ["lead-other"]
        assert s.scalar(select(exists().where(Campaign.id == "sbi-csp-october"))) is False  # a demo-workspace id
        assert s.scalar(select(func.count()).select_from(select(Campaign.id).subquery())) == 1
        assert sorted(s.scalars(union_all(select(Campaign.id), select(ContentItem.id))).all()) == ["cmp-other", "cnt-other"]
        assert s.get(Campaign, "sbi-csp-october") is None
        assert s.scalars(select(Campaign.__table__.c.id)).all() == ["cmp-other"]
        assert s.execute(update(Campaign).where(Campaign.id == "sbi-csp-october").values(name="x")).rowcount == 0
        assert s.execute(update(Campaign.__table__).where(Campaign.__table__.c.id == "sbi-csp-october").values(name="x")).rowcount == 0
        assert s.execute(delete(ActivityEvent)).rowcount == 1  # only Other Co's one event
        s.rollback()
    with Session(bind=connection) as s:
        assert s.get(Campaign, "sbi-csp-october").name != "x"


def test_a_shared_statement_object_is_never_bound_to_one_workspace(other_workspace, connection):
    """Statements are module-level constants in places: scoping must not mutate them."""
    from sqlalchemy import func

    from app.core.tenancy import bind_workspace
    from app.models import Campaign

    shared = select(select(func.count()).where(Campaign.status.is_not(None)).scalar_subquery())
    with Session(bind=connection) as s:
        bind_workspace(s, OTHER)
        assert s.scalar(shared) == 1
    with Session(bind=connection) as s:
        bind_workspace(s, DEV_WORKSPACE)  # demo workspace: its own seeded campaigns, not Other Co's
        assert s.scalar(shared) > 1
    with Session(bind=connection) as s:
        assert s.scalar(shared) > s.scalar(select(func.count()).select_from(Campaign).where(Campaign.workspace_id == OTHER))


def test_rows_never_move_between_workspaces_or_become_demo_rows(other_workspace, connection):
    from sqlalchemy import update

    from app.core.tenancy import CrossTenantWriteError, bind_workspace
    from app.models import Campaign

    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, OTHER)
        with pytest.raises(CrossTenantWriteError):
            s.execute(update(Campaign).values(workspace_id=DEV_WORKSPACE))
        with pytest.raises(CrossTenantWriteError):
            s.execute(update(Campaign.__table__).values(workspace_id=DEV_WORKSPACE))
        with pytest.raises(CrossTenantWriteError):  # live workspace: no bulk reclassification as demo data
            s.execute(update(Campaign).values(is_demo=True))
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, OTHER)
        s.get(Campaign, "cmp-other").workspace_id = DEV_WORKSPACE
        with pytest.raises(CrossTenantWriteError):
            s.flush()
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, OTHER)
        s.get(Campaign, "cmp-other").is_demo = True
        with pytest.raises(CrossTenantWriteError):
            s.flush()


def test_the_cross_workspace_opt_out_is_confined_to_the_shared_meta_asset_checks():
    """The opt-out is a literal in two functions; no request value can reach it, and Core tables (which only the
    explicit conditions cover, not the JOIN-aware loader criteria) are used nowhere else."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    option_users, table_users = [], []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(root).as_posix()
        if "CROSS_WORKSPACE_OPTION" in text or "nadia_cross_workspace" in text:
            option_users.append(rel)
        if "__table__" in text:
            table_users.append(rel)
    assert (root / "services/credentials/revocation.py").read_text(encoding="utf-8").count("CROSS_WORKSPACE_OPTION: True") == 4
    assert sorted(option_users) == ["core/tenancy.py", "services/credentials/revocation.py", "services/facebook/business.py", "services/facebook/connections.py", "services/instagram/connections.py"]
    expected = {"services/facebook/business.py": 3, "services/facebook/connections.py": 2, "services/instagram/connections.py": 2}
    for rel, count in expected.items():
        source = (root / rel).read_text(encoding="utf-8")
        assert source.count("CROSS_WORKSPACE_OPTION: True") == count  # each explicit asset/identity ownership check and shared connection check
    # tenancy (docstring), seed loader (inserts, unbound), the two checks above, unified.py (column introspection only).
    assert sorted(table_users) == ["core/tenancy.py", "seed/loader.py", "services/credentials/revocation.py", "services/facebook/business.py", "services/facebook/connections.py", "services/instagram/connections.py",
                                   "services/unified.py"]


# ------------------------------------------------------------------------------- sync-all guards (review)
def test_sync_all_never_widens_access_or_duplicates_work(connection, db_url):
    """Facebook Pages need facebook:publish (their own route's permission); a Page synced a moment ago is not queued
    again; an Instagram account with a queued job gets that job back, not a second one. The answer is "queued"."""
    from datetime import timedelta

    from app.core.tenancy import bind_workspace
    from app.models import FacebookPage
    from app.services.common import utcnow
    from app.services.connections_sync import sync_all

    from .test_instagram import ig_settings

    make_live(connection)
    ig_id, fb_id = add_live_connections(connection)
    settings = ig_settings(db_url, facebook_app_id="1", facebook_app_secret="s", facebook_redirect_uri="https://x.test/api/v1/integrations/facebook/callback")
    assert settings.facebook_configured  # both platforms configured (synthetic credentials)
    dispatched: list[str] = []
    dispatcher = lambda job_id, countdown=0.0: dispatched.append(job_id)  # noqa: E731
    with Session(bind=connection, join_transaction_mode="create_savepoint") as s:
        bind_workspace(s, DEV_WORKSPACE)
        page = s.get(FacebookPage, fb_id)
        page.token_ciphertext, page.token_key_version = "synthetic-ciphertext-not-a-token", 1  # a stored credential (never decrypted here)
        s.flush()
        denied = sync_all(s, settings, member_id=OWNER_MEMBER, dispatcher=dispatcher, can_sync_facebook=False).out()
        assert [i["reason"] for i in denied["skipped"] if i["platform"] == "facebook"] == ["forbidden"]
        first_job = denied["queued"][0]["jobId"]

        again = sync_all(s, settings, member_id=OWNER_MEMBER, dispatcher=dispatcher, can_sync_facebook=True).out()
        assert again["queued"][0] == {"platform": "instagram", "id": ig_id, "name": "@real_brand", "jobId": first_job, "deduplicated": True}
        fb_item = next(i for i in again["queued"] if i["platform"] == "facebook")
        fb_job = fb_item["jobId"]
        assert fb_job.startswith("fbj_")  # a durable job row (SYNC-1), not the Page id
        assert fb_item == {"platform": "facebook", "id": fb_id, "name": "Real Page", "jobId": fb_job, "status": "queued", "deduplicated": False}
        dup = sync_all(s, settings, member_id=OWNER_MEMBER, dispatcher=dispatcher, can_sync_facebook=True).out()
        assert next(i for i in dup["queued"] if i["platform"] == "facebook")["jobId"] == fb_job  # still queued: the same job back
        assert next(i for i in dup["queued"] if i["platform"] == "facebook")["deduplicated"] is True
        assert dispatched.count(fb_job) == 1
        s.execute(text("UPDATE facebook_sync_jobs SET status = 'succeeded', finished_at = now() WHERE id = :id"), {"id": fb_job})
        s.get(FacebookPage, fb_id).last_synced_at = utcnow() - timedelta(seconds=5)
        s.flush()
        recent = sync_all(s, settings, member_id=OWNER_MEMBER, dispatcher=dispatcher, can_sync_facebook=True).out()
        assert [i["reason"] for i in recent["skipped"] if i["platform"] == "facebook"] == ["recently_synced"]
        assert dispatched.count(first_job) == 1  # the Instagram job was handed to the worker once
        assert all(k not in str(again) for k in ("synced\": true", "completed"))  # queued, never reported as done


def test_sync_all_in_the_demo_workspace_starts_no_provider_work(connection, db_url):
    """The seeded workspace has sample accounts, not connections: nothing is queued and Meta is never involved."""
    from .test_instagram import ig_settings

    app = make_app(connection, db_url)
    app.state.settings = ig_settings(db_url)
    dispatched: list[str] = []
    app.state.job_dispatcher = lambda job_id, countdown=0.0: dispatched.append(job_id)
    with TestClient(app) as raw:
        demo = sign_in(app, raw, connection, user_id="usr_test_usr-mansi")
        assert demo.get(api("/auth/me")).json()["workspace"]["isDemo"] is True
        body = demo.post(api("/connections/sync-all")).json()
        assert body["noConnections"] is True and body["queuedCount"] == 0
    assert dispatched == []


# ------------------------------------------------------------------------- request paths bind first (review)
def test_authenticated_requests_read_tenant_data_only_through_a_bound_session(client, connection):
    """Runtime check over every authenticated GET route (and sync-all): any SELECT that touches a tenant table on a
    session with no workspace bound is recorded. Only the sign-in lookup itself may do that (it finds the membership
    that decides which workspace to bind). Public routes (sign-in, OAuth callbacks, webhooks, published-asset downloads,
    the platform-admin directory) are out of scope here: they bind per resolved record or read no tenant rows."""
    from sqlalchemy import event

    from app.core.tenancy import WORKSPACE_KEY, _tenant_tables

    sample = demo_sample(connection)  # the test's own (unbound) lookup, before recording starts
    tenant = {table.name for table in _tenant_tables()}
    unbound: set[tuple[str, str]] = set()
    current = {"path": ""}

    @event.listens_for(Session, "do_orm_execute")
    def record(state):
        if not state.is_select or state.session.info.get(WORKSPACE_KEY) is not None:
            return
        names = {getattr(t, "name", "") for t in state.statement.get_final_froms()}
        names |= {getattr(c.table, "name", "") for c in getattr(state.statement, "selected_columns", []) if getattr(c, "table", None) is not None}
        for name in names & tenant:
            unbound.add((current["path"], name))

    try:
        for path in get_routes(client.app):
            if path.startswith(("/api/v1/auth/", "/api/v1/platform/")) or "/callback" in path:
                continue  # public or identity routes (see docstring)
            current["path"] = path
            client.get(fill(path, sample))
        current["path"] = "POST /connections/sync-all"
        client.post(api("/connections/sync-all"))
    finally:
        event.remove(Session, "do_orm_execute", record)
    assert {table for _, table in unbound} <= {"team_members"}, sorted(unbound)[:10]  # the membership lookup only


def test_every_background_job_binds_its_records_workspace_before_reading_tenant_data():
    """Static guard over the worker entry points (each one loads its job row unbound, then binds that row's workspace).
    Schedulers and maintenance stay unbound on purpose: they only claim job rows and hand them to these functions."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app"
    entry_points = {
        "services/ads/sync.py": ["execute_run"],
        "services/facebook/sync.py": ["run_page_sync"],
        "services/instagram/jobs.py": ["execute_job"],
        "services/instagram/publishing.py": ["execute_publication"],
        "services/intelligence/jobs.py": ["execute_ai_job"],
        "agents/runner.py": ["execute_run", "execute_action"],
        "services/webhooks/facebook_events.py": ["handle_leadgen", "handle_feed"],
        "services/webhooks/instagram_events.py": ["handle_comment", "handle_mentions"],
    }
    missing = []
    for rel, names in entry_points.items():
        tree = ast.parse((root / rel).read_text(encoding="utf-8"))
        functions = {f.name: f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)}
        for name in names:
            body = functions.get(name)
            binds = body is not None and any(isinstance(n, ast.Call) and getattr(n.func, "id", None) == "bind_workspace" for n in ast.walk(body))
            if not binds:
                missing.append(f"{rel}::{name}")
    assert missing == []
