"""Data-source checks used by the runner (``required_sources``) and the Agents page (green/red chips + freshness).

Each check returns ``{"key", "ok", "detail", "freshAt"}``: ``ok`` is whether the source is usable, ``detail`` a short
English reason, ``freshAt`` the last successful sync (ISO) when the source has one. No secrets are read or returned —
only whether a setting is present.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.tenancy import active_workspace
from app.models import AdsSyncRun, FacebookPage, InstagramConnection
from app.models.enums import IgConnectionStatus

SOURCE_LABELS = {
    "ai": "AI provider",
    "meta_ads": "Meta ads",
    "facebook_page": "Facebook Page",
    "instagram": "Instagram",
    "whatsapp": "WhatsApp",
    "smtp": "Email (SMTP)",
}


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _ai(db: Session, settings: Settings) -> dict[str, Any]:
    ok = settings.ai_enabled
    return {"ok": ok, "detail": f"AI provider: {settings.ai_provider}" if ok else "AI_PROVIDER is none", "freshAt": None}


def meta_ads_settings(db: Session, settings: Settings, workspace_id: str | None = None, *,
                      publish: bool = False) -> tuple[Settings | None, str]:
    """The Meta ads credentials the agents use, and a short reason when there are none.

    The ad account connected with Facebook login (Settings → Facebook, ``facebook_business_connections``) comes first —
    it is what the ads sync itself uses — then ``META_ADS_ACCESS_TOKEN`` from the environment. Before this, agents only
    looked at the environment, so a workspace whose ads sync through the Facebook login saw "Meta ads not configured"
    and ads_watchdog never ran. No token is returned to callers outside the tools.
    """
    from app.core.tenancy import active_workspace
    from app.services.facebook import business

    workspace_id = workspace_id or active_workspace(db)
    if workspace_id:
        try:
            scoped = business.ads_settings(db, settings, workspace_id, publish=publish)
        except business.BusinessAccessError as exc:
            if settings.meta_ads_configured:
                return settings, "Meta ads token configured"
            return None, str(exc)[:200]
        except Exception:  # noqa: BLE001 — a broken connection row must not break the Agents page
            if settings.meta_ads_configured:
                return settings, "Meta ads token configured"
            return None, "The Facebook ad account connection could not be read; reconnect it under Settings."
        if scoped is not None:
            return scoped, "Ad account connected with Facebook login"
    if settings.meta_ads_configured:
        return settings, "Meta ads token configured"
    return None, "META_ADS_ACCESS_TOKEN is not set and no ad account is connected with Facebook login (Settings → Facebook)"


def _meta_ads(db: Session, settings: Settings) -> dict[str, Any]:
    from app.services.ads import sync  # noqa: PLC0415 (keeps the agents package import-light)

    last = db.scalar(select(func.max(AdsSyncRun.finished_at)).where(AdsSyncRun.kind == "meta", AdsSyncRun.status == "succeeded"))
    workspace_id = active_workspace(db)
    state = sync.source_state(db, settings, workspace_id) if workspace_id else None
    if not state or not state["configured"]:
        if state and state["status"] == "needs_attention":
            return {"ok": False, "detail": f"Meta Ads connection needs attention: {state['reason']}", "freshAt": _iso(last)}
        return {"ok": False, "detail": "Meta Ads is not connected for this workspace", "freshAt": _iso(last)}
    via = "Facebook Login for Business" if state["via"] == "workspace" else "the server token"
    detail = f"Connected through {via}" + ("" if last else "; no successful sync yet")
    return {"ok": True, "detail": detail, "freshAt": _iso(last)}


def _facebook_page(db: Session, settings: Settings) -> dict[str, Any]:
    pages = list(db.scalars(select(FacebookPage).where(FacebookPage.status != "disconnected")))
    if not pages:
        return {"ok": False, "detail": "No Facebook Page connected", "freshAt": None}
    usable = [p for p in pages if p.status in ("connected", "action_required")]
    last = max((p.last_synced_at for p in pages if p.last_synced_at), default=None)
    if not usable:
        return {"ok": False, "detail": "The Facebook Page connection expired", "freshAt": _iso(last)}
    return {"ok": True, "detail": f"{len(usable)} Page(s) connected", "freshAt": _iso(last)}


def _instagram(db: Session, settings: Settings) -> dict[str, Any]:
    rows = list(db.scalars(select(InstagramConnection).where(InstagramConnection.status != IgConnectionStatus.disconnected)))
    if not rows:
        return {"ok": False, "detail": "No Instagram account connected", "freshAt": None}
    usable = [c for c in rows if c.status in (IgConnectionStatus.connected, IgConnectionStatus.error)]
    last = max((c.last_synced_at for c in rows if c.last_synced_at), default=None)
    if not usable:
        return {"ok": False, "detail": "Instagram needs to be reconnected", "freshAt": _iso(last)}
    return {"ok": True, "detail": f"{len(usable)} account(s) connected", "freshAt": _iso(last)}


def _whatsapp(db: Session, settings: Settings) -> dict[str, Any]:
    # WHATSAPP_* settings do not exist yet (Phase 2); report it missing rather than pretending.
    configured = bool(getattr(settings, "whatsapp_phone_number_id", None) and getattr(settings, "whatsapp_access_token", None))
    return {"ok": configured, "detail": "WhatsApp configured" if configured else "WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_ACCESS_TOKEN are not set",
            "freshAt": None}


def _smtp(db: Session, settings: Settings) -> dict[str, Any]:
    # Agent e-mail is notification e-mail: it needs SMTP *and* the NOTIFICATIONS_EMAIL_ENABLED switch (P2-2).
    ok = settings.notification_email_available
    detail = ("SMTP configured and e-mail switched on" if ok else "SMTP_HOST / SMTP_FROM are not set" if not settings.smtp_configured
              else "NOTIFICATIONS_EMAIL_ENABLED is false (SMTP is configured)")
    return {"ok": ok, "detail": detail, "freshAt": None}


CHECKS: dict[str, Callable[[Session, Settings], dict[str, Any]]] = {
    "ai": _ai, "meta_ads": _meta_ads, "facebook_page": _facebook_page, "instagram": _instagram, "whatsapp": _whatsapp, "smtp": _smtp,
}


# Team A (lead_followup / funnel_roi): Instagram DM permission and Kiosk KAI.
IG_DM_SCOPES = ("instagram_business_manage_messages", "instagram_manage_messages")
SOURCE_LABELS.update({"instagram_dm": "Instagram DMs", "kiosk_kai": "Kiosk KAI"})


def _instagram_dm(db: Session, settings: Settings) -> dict[str, Any]:
    rows = list(db.scalars(select(InstagramConnection).where(InstagramConnection.status == IgConnectionStatus.connected)))
    granted = [c for c in rows if set(c.granted_scopes or []) & set(IG_DM_SCOPES)]
    if not granted:
        return {"ok": False, "detail": "No connected Instagram account has the instagram_manage_messages permission", "freshAt": None}
    return {"ok": True, "detail": f"{len(granted)} account(s) can send DMs", "freshAt": None}


def _kiosk_kai(db: Session, settings: Settings) -> dict[str, Any]:
    token = getattr(settings, "kiosk_kai_token", None)
    ok = bool(token and token.get_secret_value().strip())
    return {"ok": ok, "detail": "Kiosk KAI token configured" if ok else "KIOSK_KAI_TOKEN is not set", "freshAt": None}


CHECKS.update({"instagram_dm": _instagram_dm, "kiosk_kai": _kiosk_kai})


def check_source(db: Session, settings: Settings, key: str) -> dict[str, Any]:
    check = CHECKS.get(key)
    result = check(db, settings) if check else {"ok": False, "detail": f"Unknown source {key}", "freshAt": None}
    return {"key": key, "label": SOURCE_LABELS.get(key, key), **result}


def check_sources(db: Session, settings: Settings, keys) -> dict[str, dict[str, Any]]:
    return {key: check_source(db, settings, key) for key in dict.fromkeys(keys)}
