"""Authentication routes.

Public (no session): POST /auth/login, POST /auth/signup, POST /auth/invitations/preview, POST /auth/invitations/accept,
GET /auth/providers, GET /auth/google/start, GET /auth/google/callback, POST /auth/password/forgot,
POST /auth/password/reset/check, POST /auth/password/reset.
Only emails on ALLOWED_EMAIL_DOMAINS (default eko.co.in) can sign up, sign in or accept invitations.
Invitation tokens travel only in request bodies (never in URLs), so they do not end up in access logs.
Everything else requires a valid session; state-changing calls also require the CSRF header.
"""

from __future__ import annotations

import hmac
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import and_, func, select, text

from app.api.deps import DB, Ctx, commit, require, require_auth
from app.models import AuthSession, TeamMember, User
from app.schemas import auth as s
from app.services import auth as svc
from app.services import google_auth as google
from app.services import password_reset as reset
from app.services.mailer import deliver_password_reset
from app.services.audit import record_activity
from app.services.common import AUTH_KEY
from app.services.core import member_out, workspace_out
from app.services.permissions import permissions_for

router = APIRouter(prefix="/auth", tags=["auth"])
platform = APIRouter(prefix="/platform", tags=["platform administration"])


def _client_ip(request: Request) -> str | None:
    # Behind a trusted reverse proxy configure uvicorn --proxy-headers so this is the real client IP.
    return request.client.host if request.client else None


def _set_session_cookie(request: Request, response: Response, token: str) -> None:
    settings = request.app.state.settings
    response.set_cookie(
        key=settings.session_cookie_name, value=token, max_age=settings.session_max_age_hours * 3600, path="/",
        domain=settings.cookie_domain, secure=settings.cookie_secure, httponly=True, samesite=settings.cookie_samesite,
    )


def _clear_session_cookie(request: Request, response: Response) -> None:
    settings = request.app.state.settings
    response.delete_cookie(settings.session_cookie_name, path="/", domain=settings.cookie_domain,
                           secure=settings.cookie_secure, httponly=True, samesite=settings.cookie_samesite)


def _security_event(db, *, workspace_id: str, actor_id: str, title: str, summary: str, payload: dict) -> None:
    """Audit entry for authentication events (never includes passwords or tokens)."""
    record_activity(
        db, workspace_id=workspace_id, category="security", kind="Authentication", kind_icon="lock", kind_tone="neutral",
        kind_icon_class="text-text-secondary", title=title, summary=summary, narrative=summary,
        target={"label": "Sys/Auth", "to": "/settings?tab=security", "module": "Security"}, actor_id=actor_id, payload=payload,
    )


def _me(db, request: Request, ctx: svc.AuthContext) -> s.AuthMeOut:
    db.info[AUTH_KEY] = ctx
    user = db.get(User, ctx.user_id)
    session = db.get(AuthSession, ctx.session_id)
    return s.AuthMeOut(
        user=s.UserOut(id=user.id, name=user.name, email=user.email, is_platform_admin=user.is_platform_admin),
        member=member_out(db.get(TeamMember, ctx.member_id)), workspace=workspace_out(db), role=ctx.role,
        permissions=permissions_for(ctx.role), csrf_token=svc.csrf_for(request.app.state.settings, ctx),
        session=s.SessionInfoOut(current=True, **{k: v for k, v in _summary(session).items()}),
    )


def _summary(session: AuthSession) -> dict:
    data = svc.session_summary(session)
    return {"id": data["id"], "created_at": data["createdAt"], "last_seen_at": data["lastSeenAt"], "idle_expires_at": data["idleExpiresAt"],
            "absolute_expires_at": data["absoluteExpiresAt"], "user_agent": data["userAgent"], "ip_address": data["ipAddress"]}


def _ctx_for(session: AuthSession, member: TeamMember) -> svc.AuthContext:
    return svc.AuthContext(user_id=session.user_id, member_id=member.id, workspace_id=session.workspace_id, role=member.access.value,
                           session_id=session.id, session_token_digest=session.token_hash)


# ------------------------------------------------------------------------------------- public
@router.post("/login", response_model=s.AuthMeOut, summary="Sign in with email + password (sets an HttpOnly session cookie)",
             responses={401: {"description": "Invalid credentials"}, 429: {"description": "Rate limited"}})
def login(body: s.LoginIn, request: Request, response: Response, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    token, session, user, member = svc.login(
        db, settings, request.app.state.rate_limiter, email=body.email, password=body.password.get_secret_value(),
        ip=_client_ip(request), user_agent=request.headers.get("user-agent"),
    )
    ctx = _ctx_for(session, member)
    _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Signed In",
                    summary=f"{user.name} signed in.", payload={"type": "AUTH_LOGIN", "session_id": session.id})
    result = _me(db, request, ctx)
    commit(db, None)
    _set_session_cookie(request, response, token)
    return result


SIGNUP_MESSAGE = ("If this email can be registered, your request was sent to the workspace admins. "
                  "You can sign in once an owner or admin approves it.")


@router.post("/signup", response_model=s.SignupOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Request an account (allowed email domains only); an Owner/Admin must approve it before sign-in",
             responses={403: {"description": "Domain not allowed or sign-up disabled"}, 429: {"description": "Rate limited"}})
def signup(body: s.SignupIn, request: Request, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    member = svc.signup(db, settings, request.app.state.rate_limiter, name=body.name, email=body.email,
                        password=body.password.get_secret_value(), ip=_client_ip(request))
    if member is not None:
        _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Sign-up Requested",
                        summary=f"{member.name} ({member.email}) requested access. An owner or admin must approve it in Settings → Workspace & Team.",
                        payload={"type": "AUTH_SIGNUP_REQUESTED", "member_id": member.id})
    commit(db, None)
    return s.SignupOut(message=SIGNUP_MESSAGE)


@router.post("/invitations/preview", response_model=s.InvitationPreviewOut, summary="Preview an invitation (public; 404 if invalid/expired)")
def preview_invitation(body: s.InvitationTokenIn, request: Request, db: DB):
    svc.ensure_rate_limit_ok(request.app.state.rate_limiter, request.app.state.settings, _client_ip(request))
    return svc.preview_invitation(db, body.token)


@router.post("/invitations/accept", response_model=s.AuthMeOut, summary="Accept an invitation: set a password (or confirm it) and sign in")
def accept_invitation(body: s.AcceptInvitationIn, request: Request, response: Response, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    token, session, user, member = svc.accept_invitation(
        db, settings, request.app.state.rate_limiter, token=body.token, name=body.name, password=body.password.get_secret_value(),
        ip=_client_ip(request), user_agent=request.headers.get("user-agent"),
    )
    _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Invitation Accepted",
                    summary=f"{user.name} accepted their invitation and joined as {member.access.value}.",
                    payload={"type": "AUTH_INVITATION_ACCEPTED", "member_id": member.id})
    result = _me(db, request, _ctx_for(session, member))
    commit(db, None)
    _set_session_cookie(request, response, token)
    return result


@router.get("/providers", response_model=s.AuthProvidersOut, summary="Sign-in methods offered by this deployment (public)")
def providers(request: Request):
    settings = request.app.state.settings
    return s.AuthProvidersOut(google=settings.google_configured, signup=settings.signup_enabled)


# ------------------------------------------------------------------------------ Google sign-in
def _google_client(request: Request) -> google.GoogleClient:
    client = getattr(request.app.state, "google_client", None)
    if client is None:
        client = request.app.state.google_client = google.GoogleClient(request.app.state.settings)
    return client


def _flow_cookie_path(request: Request) -> str:
    return f"{request.app.state.settings.api_prefix.rstrip('/')}/auth/google"


def _google_redirect(request: Request, location: str) -> RedirectResponse:
    settings = request.app.state.settings
    response = RedirectResponse(location, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(google.FLOW_COOKIE, path=_flow_cookie_path(request), domain=settings.cookie_domain,
                           secure=settings.cookie_secure, httponly=True, samesite="lax")
    return response


def _google_outcome(request: Request, mode: str, outcome: str) -> RedirectResponse:
    page = "/signup" if mode == "signup" else "/login"
    base = request.app.state.settings.frontend_url.rstrip("/")
    return _google_redirect(request, f"{base}{page}?{urlencode({'google': outcome})}")


@router.get("/google/start", summary="Start Google sign-in / sign-up (redirects to Google)", response_class=RedirectResponse,
            responses={303: {"description": "Redirect to Google (or back to the app when Google sign-in is unavailable)"}})
def google_start(request: Request, mode: str = Query("login", pattern="^(login|signup)$"), next: str | None = Query(None, max_length=500)):
    settings = request.app.state.settings
    if not settings.google_configured:
        return _google_outcome(request, mode, "error")
    try:
        svc.ensure_rate_limit_ok(request.app.state.rate_limiter, settings, _client_ip(request))
    except svc.RateLimitedError:
        return _google_outcome(request, mode, "error")
    flow = google.new_flow(mode, next)
    response = RedirectResponse(google.authorize_url(settings, flow), status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    # SameSite=Lax: the browser sends it on Google's top-level redirect back to the callback.
    response.set_cookie(google.FLOW_COOKIE, google.encode_flow(settings, flow), max_age=google.FLOW_TTL_SECONDS, path=_flow_cookie_path(request),
                        domain=settings.cookie_domain, secure=settings.cookie_secure, httponly=True, samesite="lax")
    return response


@router.get("/google/callback", summary="OAuth redirect target registered in Google Cloud Console", response_class=RedirectResponse,
            responses={303: {"description": "Back to the app: signed in, or /login?google=<status>"}})
def google_callback(request: Request, db: DB, state: str | None = Query(None, max_length=200), code: str | None = Query(None, max_length=2048),
                    error: str | None = Query(None, max_length=100)):
    settings = request.app.state.settings
    flow = google.decode_flow(settings, request.cookies.get(google.FLOW_COOKIE))
    mode = flow.mode if flow else "login"
    if flow is None or not state or not hmac.compare_digest(flow.state, state):
        google.logger.info("Google sign-in rejected: missing/expired flow cookie or state mismatch (ip=%s)", _client_ip(request))
        return _google_outcome(request, mode, "error")
    if error:
        return _google_outcome(request, mode, "cancelled" if error == "access_denied" else "error")
    if not settings.google_configured or not code:
        return _google_outcome(request, mode, "error")
    try:
        svc.ensure_rate_limit_ok(request.app.state.rate_limiter, settings, _client_ip(request))
        client = _google_client(request)
        tokens = client.exchange_code(code, flow.code_verifier)
        id_token = tokens.get("id_token") if isinstance(tokens, dict) else None
        if not isinstance(id_token, str):
            raise google.GoogleAuthError("error", "token response has no id_token")
        claims = google.verify_id_token(settings, client, id_token, nonce=flow.nonce)
        result = google.complete_sign_in(db, settings, claims, ip=_client_ip(request), user_agent=request.headers.get("user-agent"))
    except svc.RateLimitedError:
        db.rollback()
        return _google_outcome(request, mode, "error")
    except google.GoogleAuthError as exc:
        db.rollback()
        google.logger.info("Google sign-in ended with %s: %s (ip=%s)", exc.outcome, exc, _client_ip(request))
        return _google_outcome(request, mode, exc.outcome)

    if result.outcome == "pending":
        member = result.new_request
        if member is not None:
            _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Sign-up Requested",
                            summary=f"{member.name} ({member.email}) requested access with Google. "
                                    "An owner or admin must approve it in Settings → Workspace & Team.",
                            payload={"type": "AUTH_SIGNUP_REQUESTED", "member_id": member.id, "method": "google"})
        commit(db, None)
        return _google_outcome(request, mode, "pending")

    user, member, session = result.user, result.member, result.session
    if result.linked:
        _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Google Account Linked",
                        summary=f"{user.name} linked a Google account for sign-in.", payload={"type": "AUTH_GOOGLE_LINKED"})
    _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Signed In",
                    summary=f"{user.name} signed in with Google.", payload={"type": "AUTH_LOGIN", "session_id": session.id, "method": "google"})
    commit(db, None)
    response = _google_redirect(request, f"{settings.frontend_url.rstrip('/')}{flow.next}")
    _set_session_cookie(request, response, result.token)
    return response


# ---------------------------------------------------------------------------- forgot password
@router.post("/password/forgot", response_model=s.MessageOut, status_code=status.HTTP_202_ACCEPTED,
             summary="Email a password reset link (same answer whether or not the account exists)",
             responses={429: {"description": "Rate limited (per email and per IP)"}})
def forgot_password(body: s.ForgotPasswordIn, request: Request, background: BackgroundTasks, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    result = reset.request_reset(db, settings, request.app.state.rate_limiter, email=body.email, ip=_client_ip(request))
    if result.user is not None:
        for member in reset.audit_workspaces(db, result.user.id):
            _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Password Reset Requested",
                            summary=f"A password reset link was requested for {result.user.name}.",
                            payload={"type": "AUTH_PASSWORD_RESET_REQUESTED"})
    commit(db, None)
    if result.link and result.email:
        # Sent after the response (FastAPI background task): the raw link never goes through the Celery broker.
        background.add_task(deliver_password_reset, settings, to=result.email, link=result.link)
    return s.MessageOut(status="accepted", message=reset.FORGOT_MESSAGE)


@router.post("/password/reset/check", response_model=s.ResetTokenCheckOut, summary="Is this reset link still valid? (public)")
def check_reset_token(body: s.ResetTokenIn, request: Request, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    return s.ResetTokenCheckOut(valid=reset.check_token(db, settings, request.app.state.rate_limiter, token=body.token, ip=_client_ip(request)))


@router.post("/password/reset", response_model=s.MessageOut, summary="Set a new password with a reset link (signs out every session)",
             responses={400: {"description": "Invalid, used or expired link"}, 422: {"description": "Password policy"},
                        429: {"description": "Rate limited"}})
def reset_password(body: s.ResetPasswordIn, request: Request, db: DB):
    settings = request.app.state.settings
    svc.check_origin(settings, "POST", request.headers.get("origin"))
    user, revoked = reset.reset_password(db, settings, request.app.state.rate_limiter, token=body.token,
                                         new_password=body.new_password.get_secret_value(), ip=_client_ip(request))
    plural = "" if revoked == 1 else "s"
    for member in reset.audit_workspaces(db, user.id):
        _security_event(db, workspace_id=member.workspace_id, actor_id=member.id, title="Password Reset",
                        summary=f"{user.name} reset their password with an emailed link; {revoked} session{plural} signed out.",
                        payload={"type": "AUTH_PASSWORD_RESET", "revoked_sessions": revoked})
    commit(db, None)
    return s.MessageOut(status="ok", message=reset.RESET_MESSAGE)


# ---------------------------------------------------------------------------------- signed in
@router.get("/me", response_model=s.AuthMeOut, summary="Current user, workspace, role, permissions and CSRF token")
def me(request: Request, db: DB, ctx: Ctx):
    return _me(db, request, ctx)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Sign out (revokes this session)")
def logout(request: Request, db: DB, ctx: Ctx):
    svc.logout(db, ctx)
    user = db.get(User, ctx.user_id)
    _security_event(db, workspace_id=ctx.workspace_id, actor_id=ctx.member_id, title="Signed Out", summary=f"{user.name} signed out.",
                    payload={"type": "AUTH_LOGOUT", "session_id": ctx.session_id})
    commit(db, None)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(request, response)
    return response


@router.post("/password", response_model=s.PasswordChangedOut, summary="Change password (signs out your other sessions)")
def change_password(body: s.PasswordChangeIn, request: Request, db: DB, ctx: Ctx):
    revoked = svc.change_password(db, request.app.state.settings, ctx, current_password=body.current_password.get_secret_value(),
                                  new_password=body.new_password.get_secret_value())
    _security_event(db, workspace_id=ctx.workspace_id, actor_id=ctx.member_id, title="Password Changed",
                    summary=f"Password changed; {revoked} other session{'' if revoked == 1 else 's'} signed out.",
                    payload={"type": "AUTH_PASSWORD_CHANGED", "revoked_sessions": revoked})
    return commit(db, s.PasswordChangedOut(revoked_sessions=revoked))


@router.get("/sessions", response_model=list[s.SessionInfoOut], summary="Your active sessions")
def list_sessions(db: DB, ctx: Ctx):
    return [s.SessionInfoOut(current=x.id == ctx.session_id, **_summary(x)) for x in svc.list_sessions(db, ctx)]


@router.get("/workspace/member-login-activity", response_model=list[s.WorkspaceMemberLoginActivityOut],
            summary="Workspace admins: member sign-in recency and active session counts")
def workspace_member_login_activity(db: DB, ctx: Ctx, _perm=require("team:manage")):
    """Return workspace-scoped sign-in summaries without passwords, tokens, IPs, or browser fingerprints."""
    members = db.scalars(
        select(TeamMember)
        .where(TeamMember.workspace_id == ctx.workspace_id)
        .order_by(TeamMember.position, TeamMember.created_at)
    ).all()
    now = svc.utcnow()
    session_rows = db.execute(
        select(
            AuthSession.user_id,
            func.max(AuthSession.created_at),
            func.max(AuthSession.last_seen_at),
            func.count(AuthSession.id).filter(and_(
                AuthSession.revoked_at.is_(None),
                AuthSession.idle_expires_at > now,
                AuthSession.absolute_expires_at > now,
                User.is_active.is_(True),
                TeamMember.status == "active",
            )),
        )
        .join(User, User.id == AuthSession.user_id)
        .join(TeamMember, and_(
            TeamMember.user_id == AuthSession.user_id,
            TeamMember.workspace_id == AuthSession.workspace_id,
        ))
        .where(AuthSession.workspace_id == ctx.workspace_id)
        .group_by(AuthSession.user_id)
    ).all()
    activity = {
        row[0]: (row[1], row[2], row[3])
        for row in session_rows
    }
    return [
        s.WorkspaceMemberLoginActivityOut(
            member_id=member.id,
            name=member.name,
            email=member.email,
            role=member.role,
            access=getattr(member.access, "value", member.access),
            status=getattr(member.status, "value", member.status),
            last_login_at=(activity[member.user_id][0].isoformat() if member.user_id in activity and activity[member.user_id][0] else None),
            last_seen_at=(activity[member.user_id][1].isoformat() if member.user_id in activity and activity[member.user_id][1] else None),
            active_sessions=(activity[member.user_id][2] if member.user_id in activity else 0),
        )
        for member in members
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Revoke one of your sessions")
def revoke_session(db: DB, ctx: Ctx, session_id: str = Path(min_length=4, max_length=40)):
    svc.revoke_session(db, ctx, session_id)
    _security_event(db, workspace_id=ctx.workspace_id, actor_id=ctx.member_id, title="Session Revoked",
                    summary="A session was signed out from Settings → Security.", payload={"type": "AUTH_SESSION_REVOKED", "session_id": session_id})
    commit(db, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sessions/revoke-others", response_model=s.RevokedOut, summary="Sign out all of your other sessions")
def revoke_others(db: DB, ctx: Ctx):
    revoked = svc.revoke_sessions(db, user_id=ctx.user_id, reason="revoked_by_user", except_session_id=ctx.session_id)
    _security_event(db, workspace_id=ctx.workspace_id, actor_id=ctx.member_id, title="Other Sessions Revoked",
                    summary=f"Signed out {revoked} other session{'' if revoked == 1 else 's'}.", payload={"type": "AUTH_SESSIONS_REVOKED", "count": revoked})
    return commit(db, s.RevokedOut(revoked=revoked))


# ------------------------------------------------------------------------------ platform admin
@platform.get("/workspaces", response_model=list[s.PlatformWorkspaceOut], dependencies=[Depends(require_auth)],
              summary="Platform administrators only: workspace directory (no tenant data)")
def platform_workspaces(db: DB, ctx: Ctx):
    user = db.get(User, ctx.user_id)
    if not user or not user.is_platform_admin:
        raise svc.ForbiddenError("Platform administrator access required.")
    # Raw SQL on purpose: this is a cross-workspace directory, outside the tenant filter, and it
    # exposes only workspace names and member counts — never workspace data.
    rows = db.execute(text(
        "SELECT w.id, w.name, w.plan, count(m.id) AS members FROM workspaces w "
        "LEFT JOIN team_members m ON m.workspace_id = w.id AND m.status = 'active' GROUP BY w.id ORDER BY w.name"
    )).all()
    return [s.PlatformWorkspaceOut(id=r.id, name=r.name, plan=r.plan, members=r.members) for r in rows]
