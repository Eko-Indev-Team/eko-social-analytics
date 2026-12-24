"""Live answers from NADIA's own database, as cards.

Every function takes the request's tenant-bound session (ORM reads are filtered to the workspace) and returns
``(text, cards)``. Leads go through ``unified_leads`` so the role masking of the Leads page applies: names only with
``ads:leads``, phones never (the chat does not even show the masked phone). When a source is empty the answer says so
and says what to connect, instead of showing zeros as if they were results.

Card shapes (the frontend renders each ``type``):
  stats    {title, tiles:[{label, value, hint?, tone?}]}
  ranking  {title, metric, items:[{name, value, display, sub?, share}]}
  compare  {title, left, right, rows:[{label, left, right, better, hint?}], winner?, note?}
  lead     {id, source, platform, campaign, ad, created_at, qualification, name?}
  agents   {items:[{key, title, description, state, implemented}]}
  tables   {items:[{table, holds, rows}]}
  pages    {items:[{path, title, purpose, buttons}]}
  creative {items:[{angle, language, headline, primaryText, description, ctaText}]}
  notice   {tone: info|warn, title, text, path?}
  link     {path, label}
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.chat.lang import L
from app.services.auth import AuthContext
from app.services.common import utcnow

Card = dict[str, Any]
Answer = tuple[str, list[Card]]
NO_CAMPAIGN = "Not linked to a campaign"


# ------------------------------------------------------------------------------------------------ helpers
def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def inr(value: float | None) -> str:
    if value is None:
        return "—"
    value = float(value)
    if value >= 1e7:
        return f"₹{value / 1e7:.2f} Cr"
    if value >= 1e5:
        return f"₹{value / 1e5:.2f} L"
    return f"₹{value:,.0f}" if value >= 100 else f"₹{value:,.2f}"


def num(value: float | int | None) -> str:
    if value is None:
        return "—"
    value = float(value)
    if value >= 1e5:
        return f"{value / 1e5:.1f} L"
    if value >= 1e3:
        return f"{value / 1e3:.1f}K"
    return f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}%"


def _ranking(title: str, metric: str, rows: list[tuple[str, float, str, str | None]]) -> Card:
    top = max((r[1] for r in rows), default=0) or 1
    return {"type": "ranking", "title": title, "metric": metric,
            "items": [{"name": n, "value": v, "display": d, "sub": s, "share": round(v / top, 3) if top else 0} for n, v, d, s in rows]}


# Lead attribution (services/lead_attribution.py, from the leads-attribution branch) gives each unified lead an
# ``attribution`` (counted_under facebook/instagram, certainty exact/tagged/unrecorded/organic/none, chip, campaign, ad).
# Read it when present; without it fall back to the lead's own platform / campaign_name.
def _attr(i: Any) -> Any | None:
    return getattr(i, "attribution", None)


def lead_tab(i: Any) -> str | None:
    """The Leads page tab a lead is counted under (Facebook / Instagram), or None. A Meta-ad lead whose platform was not
    recorded counts under Facebook, as on the Leads page (services/lead_attribution.py)."""
    a = _attr(i)
    if a is not None:
        return a.counted_under
    if i.kind == "ad":
        from app.services import lead_attribution as la

        return la.for_lead_form(i.platform).tab
    return i.platform


def lead_unrecorded(i: Any) -> bool:
    """A Meta-ad lead whose Facebook/Instagram placement was not recorded (still counted under Facebook)."""
    a = _attr(i)
    return a.certainty == "unrecorded" if a is not None else (i.kind == "ad" and i.platform not in ("facebook", "instagram"))


def lead_campaign(i: Any) -> str | None:
    a = _attr(i)
    return (a.campaign if a is not None and a.campaign else None) or i.campaign_name


def _leads_out(db: Session, ctx: AuthContext) -> Any:
    """The Leads page's own read (``unified_leads``), unfiltered: its items, tab ``counts`` and ``attribution_counts``."""
    from app.services.unified import unified_leads

    return unified_leads(db, ctx, page=1, page_size=100_000)


def _all_leads(db: Session, ctx: AuthContext) -> list[Any]:
    return list(_leads_out(db, ctx).items)


def platform_counts(out: Any) -> dict[str, int]:
    """Lead counts per platform exactly as the Leads page tabs show them: taken from the same ``counts`` and
    ``attribution_counts`` the page reads, so the chat and the page cannot drift. Facebook includes the Meta-ad leads whose
    platform Meta did not record (owner's decision, 2026-12-24); ``facebook_unrecorded`` says how many."""
    c, a = out.counts, out.attribution_counts
    return {"all": c.all, "facebook": c.facebook, "instagram": c.instagram, "kiosk": c.kiosk,
            "facebook_confirmed": a.facebook_exact + a.facebook_tagged, "facebook_unrecorded": a.facebook_unrecorded}


def facebook_split_text(lang: str, counts: dict[str, int]) -> str:
    """"199 = 49 confirmed + 150 platform not recorded"."""
    return L(lang, f"{counts['facebook']:,} = {counts['facebook_confirmed']:,} confirmed + {counts['facebook_unrecorded']:,} platform not recorded",
             f"{counts['facebook']:,} = {counts['facebook_confirmed']:,} confirmed + {counts['facebook_unrecorded']:,} platform record nahi",
             f"{counts['facebook']:,} = {counts['facebook_confirmed']:,} पक्के + {counts['facebook_unrecorded']:,} प्लेटफ़ॉर्म दर्ज नहीं")


def _ads(db: Session) -> list[Any]:
    from app.models import AdsMetaAd

    return list(db.scalars(select(AdsMetaAd)))


def _lead_rows_by_ad(db: Session) -> Counter:
    from app.models import AdsLead

    return Counter({ad_id: int(n) for ad_id, n in db.execute(
        select(AdsLead.ad_id, func.count()).where(AdsLead.ad_id.is_not(None)).group_by(AdsLead.ad_id))})


def no_ads_notice(lang: str) -> Card:
    return {"type": "notice", "tone": "warn", "path": "/settings",
            "title": L(lang, "No Meta ads in NADIA yet", "NADIA mein abhi koi Meta ad nahi hai", "NADIA में अभी कोई Meta ऐड नहीं है"),
            "text": L(lang, "Connect the ad account that runs Eko's ads (Settings → Integrations → Meta ads, or META_ADS_ACCOUNT_IDS) "
                            "and run a sync. If the Bank Sakhi ads run from a different ad account, add that account too.",
                      "Jo ad account Eko ke ads chalata hai use connect karo (Settings → Integrations → Meta ads, ya META_ADS_ACCOUNT_IDS) "
                      "aur sync chalao. Bank Sakhi ke ads kisi doosre ad account se chalte hain to woh account bhi jodo.")}


def _no_delivery_notice(lang: str, count: int) -> Card:
    return {"type": "notice", "tone": "warn", "path": "/ads",
            "title": L(lang, f"{count} ads synced, none has delivered yet", f"{count} ads sync hue, par kisi ne abhi deliver nahi kiya"),
            "text": L(lang, "Spend, impressions and leads are all zero in the connected ad account. If Eko's live ads "
                            "(e.g. Bank Sakhi) run from another ad account, connect that one in Settings → Integrations.",
                      "Connected ad account mein spend, impressions aur leads sab zero hain. Agar Eko ke live ads (jaise Bank "
                      "Sakhi) kisi doosre ad account se chal rahe hain, to woh Settings → Integrations mein jodo.")}


# ------------------------------------------------------------------------------------------------ leads
def leads_by_campaign(db: Session, ctx: AuthContext, lang: str, limit: int = 8) -> Answer:
    out = _leads_out(db, ctx)
    items = list(out.items)
    counts = platform_counts(out)
    if not items:
        return (L(lang, "There are no leads in NADIA yet.", "NADIA mein abhi koi lead nahi hai."),
                [{"type": "notice", "tone": "info", "path": "/leads", "title": L(lang, "No leads yet", "Abhi koi lead nahi"),
                  "text": L(lang, "Leads arrive from Instagram (comments, DMs), Meta lead forms and the Kiosk Application Form "
                                  "once those are connected and synced.",
                            "Leads Instagram (comments, DMs), Meta lead forms aur Kiosk form se aate hain, jab woh connect aur sync ho.")}])
    by_campaign = Counter((lead_campaign(i) or NO_CAMPAIGN) for i in items)
    qualified = Counter((lead_campaign(i) or NO_CAMPAIGN) for i in items if i.qualification_status in ("sbi_strong", "esaf_strong"))
    ranked = [(n, c) for n, c in by_campaign.most_common() if n != NO_CAMPAIGN][:limit]
    total = len(items)
    rows = [(n, float(c), f"{c:,}", L(lang, f"{qualified[n]} strongly qualified · {c / total:.0%} of all", f"{qualified[n]} strong qualified · kul ka {c / total:.0%}"))
            for n, c in ranked]
    cards: list[Card] = []
    if ranked:
        best, best_n = ranked[0]
        text = L(lang, f"“{best}” brought the most leads: {best_n:,} of {total:,}.",
                 f"Sabse zyada leads “{best}” campaign se aayi: {total:,} mein se {best_n:,}.",
                 f"सबसे ज़्यादा लीड “{best}” कैंपेन से आईं: {total:,} में से {best_n:,}.")
        cards.append(_ranking(L(lang, "Leads by campaign", "Campaign ke hisaab se leads"), "leads", rows))
    else:
        text = L(lang, f"{total:,} leads, but none is linked to a campaign yet.", f"{total:,} leads hain, par koi campaign se linked nahi.")
    unlinked = by_campaign.get(NO_CAMPAIGN, 0)
    cards.append({"type": "stats", "title": L(lang, "All leads", "Saari leads"), "tiles": [
        {"label": L(lang, "Total"), "value": f"{total:,}", "tone": "gold"},
        {"label": "Facebook", "value": f"{counts['facebook']:,}", "tone": "blue",
         **({"hint": facebook_split_text(lang, counts)} if counts["facebook_unrecorded"] else {})},
        {"label": "Instagram", "value": f"{counts['instagram']:,}", "tone": "pink"},
        {"label": L(lang, "No campaign", "Bina campaign"), "value": f"{unlinked:,}", "tone": "muted",
         "hint": L(lang, "Kiosk form rows without a campaign tag, or Instagram leads", "Kiosk form ya Instagram leads jinka campaign tag nahi")},
    ]})
    cards.append({"type": "link", "path": "/leads", "label": L(lang, "Open Leads", "Leads kholo")})
    return text, cards


def lead_source(db: Session, ctx: AuthContext, lang: str, lead_id: str) -> Answer:
    wanted = lead_id.strip().lower()
    items = _all_leads(db, ctx)
    match = next((i for i in items if i.id.lower() == wanted), None) or next(
        (i for i in items if i.id.lower().split(":", 1)[-1] == wanted.split(":", 1)[-1]), None)
    if match is None:
        return (L(lang, f"I can't find lead {lead_id}. Use the id shown on the Leads page (e.g. ad:123…, ig:…, kiosk:…).",
                  f"Lead {lead_id} nahi mili. Leads page par dikhne wali id do (jaise ad:123…, ig:…, kiosk:…)."),
                [{"type": "link", "path": "/leads", "label": L(lang, "Open Leads", "Leads kholo")}])
    attr = _attr(match)
    campaign = lead_campaign(match)
    platform = (attr.chip if attr is not None and attr.chip else None) or match.platform or ("kiosk form" if match.kind == "kiosk" else None)
    where = campaign or L(lang, "no campaign recorded", "koi campaign record nahi")
    text = L(lang, f"Lead {match.id} came from {match.source_label}" + (f", campaign “{where}”" if campaign else f" ({where})") + ".",
             f"Lead {match.id} {match.source_label} se aayi" + (f", campaign “{where}”" if campaign else f" ({where})") + ".")
    card = {"type": "lead", "id": match.id, "source": match.source_label, "platform": platform, "campaign": campaign,
            "ad": (attr.ad if attr is not None and attr.ad else None) or match.ad_name, "created_at": match.created_at, "qualification": match.qualification_status,
            "name": match.name}  # None unless the role may see names
    cards: list[Card] = [card]
    if attr is not None and attr.evidence:
        card["evidence"] = attr.evidence
    if lead_unrecorded(match):
        cards.append({"type": "notice", "tone": "info", "title": L(lang, "Platform not recorded", "Platform record nahi hua"),
                      "text": L(lang, "Meta did not say whether this lead came from Facebook or Instagram. It is counted under "
                                      "Facebook, as on the Leads page.",
                                "Meta ne nahi bataya ki yeh lead Facebook se aayi ya Instagram se. Leads page ki tarah yeh Facebook "
                                "mein gini gayi hai.")})
    return text, cards


# ------------------------------------------------------------------------------------------------ ads
def _ad_rows(db: Session) -> list[dict[str, Any]]:
    ads = _ads(db)
    lead_rows = _lead_rows_by_ad(db)
    out = []
    for ad in ads:
        m = ad.metrics or {}
        spend, impressions, clicks = _num(m.get("spend")), _num(m.get("impressions")), _num(m.get("link_clicks") or m.get("clicks"))
        leads = lead_rows.get(ad.ad_id) or int(_num(m.get("leads")))
        ctr = _num(m.get("ctr")) if m.get("ctr") is not None else (clicks / impressions * 100 if impressions else None)
        out.append({"ad": ad.ad_name or ad.campaign_name or ad.ad_id, "campaign": ad.campaign_name or "—", "status": ad.status,
                    "spend": spend, "impressions": impressions, "clicks": clicks, "leads": leads, "ctr": ctr,
                    "cpl": spend / leads if leads else None})
    return out


def best_ads(db: Session, lang: str, metric: str = "leads", limit: int = 6) -> Answer:
    rows = _ad_rows(db)
    if not rows:
        return L(lang, "No Meta ads are synced into NADIA yet, so I can't rank ads.", "Abhi NADIA mein Meta ads sync nahi hue, isliye ranking nahi de sakti."), [no_ads_notice(lang)]
    delivered = [r for r in rows if r["impressions"] > 0 or r["spend"] > 0 or r["leads"] > 0]
    if not delivered:
        return L(lang, f"{len(rows)} ads are synced but none has delivered yet.", f"{len(rows)} ads sync hain par kisi ne deliver nahi kiya."), [_no_delivery_notice(lang, len(rows))]
    if metric == "cpl":
        pool = sorted((r for r in delivered if r["cpl"] is not None), key=lambda r: r["cpl"])[:limit]
        top = max((1 / r["cpl"] for r in pool if r["cpl"]), default=1)
        title = L(lang, "Lowest cost per lead", "Sabse sasti lead (CPL)")
        items = [{"name": r["ad"], "value": r["cpl"], "display": inr(r["cpl"]), "sub": f"{r['leads']} leads · {inr(r['spend'])} · {r['campaign']}",
                  "share": round((1 / r["cpl"]) / top, 3) if r["cpl"] else 0} for r in pool]
        card = {"type": "ranking", "title": title, "metric": "cpl", "items": items}
        best = pool[0] if pool else None
        text = (L(lang, f"Cheapest leads: “{best['ad']}” at {inr(best['cpl'])} per lead ({best['leads']} leads).",
                  f"Sabse sasti leads “{best['ad']}” se: {inr(best['cpl'])} per lead ({best['leads']} leads).") if best
                else L(lang, "No ad has leads yet, so cost per lead can't be compared.", "Kisi ad par abhi lead nahi, CPL compare nahi ho sakta."))
        return text, [card]
    if metric == "ctr":
        pool = sorted((r for r in delivered if r["ctr"] is not None and r["impressions"] >= 500), key=lambda r: -r["ctr"])[:limit]
        rows_ = [(r["ad"], r["ctr"], pct(r["ctr"]), f"{num(r['impressions'])} impressions · {r['campaign']}") for r in pool]
        best = pool[0] if pool else None
        text = (L(lang, f"Best click-through: “{best['ad']}” at {pct(best['ctr'])}.", f"Sabse accha CTR “{best['ad']}” ka: {pct(best['ctr'])}.") if best
                else L(lang, "No ad has 500+ impressions yet, too little to judge CTR.", "Kisi ad ke 500+ impressions nahi, CTR judge karna jaldi hai."))
        return text, [_ranking(L(lang, "Best click-through rate (500+ impressions)", "Sabse accha CTR (500+ impressions)"), "ctr", rows_)]
    pool = sorted(delivered, key=lambda r: (-r["leads"], r["cpl"] or 1e12))[:limit]
    rows_ = [(r["ad"], float(r["leads"]), f"{r['leads']:,}", f"CPL {inr(r['cpl'])} · CTR {pct(r['ctr'])} · {r['campaign']}") for r in pool]
    best = pool[0]
    text = L(lang, f"Best ad by leads: “{best['ad']}” — {best['leads']:,} leads at {inr(best['cpl'])} each.",
             f"Leads ke hisaab se best ad “{best['ad']}”: {best['leads']:,} leads, {inr(best['cpl'])} per lead.",
             f"लीड के हिसाब से सबसे अच्छा ऐड “{best['ad']}”: {best['leads']:,} लीड, {inr(best['cpl'])} प्रति लीड.")
    return text, [_ranking(L(lang, "Top ads by leads", "Sabse zyada leads wale ads"), "leads", rows_),
                  {"type": "link", "path": "/ads/performance", "label": L(lang, "Open Ads performance", "Ads performance kholo")}]


def campaign_ranking(db: Session, ctx: AuthContext, lang: str) -> Answer:
    """Campaign view from both sides: leads (all sources) and Meta spend per campaign."""
    text, cards = leads_by_campaign(db, ctx, lang)
    rows = _ad_rows(db)
    spend: dict[str, float] = defaultdict(float)
    for r in rows:
        spend[r["campaign"]] += r["spend"]
    top = sorted(((c, s) for c, s in spend.items() if s > 0), key=lambda x: -x[1])[:6]
    if top:
        cards.insert(1, _ranking(L(lang, "Meta spend by campaign", "Campaign ke hisaab se Meta kharcha"), "spend",
                                 [(c, s, inr(s), None) for c, s in top]))
    return text, cards


# ------------------------------------------------------------------------------------------------ Facebook vs Instagram
def _organic(db: Session, days: int = 30) -> dict[str, dict[str, float]]:
    from app.models import FacebookPost, InstagramMedia

    since = utcnow() - timedelta(days=days)
    fb = list(db.scalars(select(FacebookPost).where(FacebookPost.created_time >= since)))
    ig = list(db.scalars(select(InstagramMedia).where(InstagramMedia.posted_at >= since, InstagramMedia.removed_at.is_(None))))
    fb_eng = sum((p.likes or 0) + (p.comments or 0) + (p.shares or 0) for p in fb)
    ig_eng = sum((m.like_count or 0) + (m.comments_count or 0) for m in ig)
    return {"facebook": {"posts": len(fb), "engagement": fb_eng, "per_post": fb_eng / len(fb) if fb else None},
            "instagram": {"posts": len(ig), "engagement": ig_eng, "per_post": ig_eng / len(ig) if ig else None}}


def _better(a: float | None, b: float | None, lower_is_better: bool = False) -> str | None:
    if a is None or b is None or a == b:
        return None
    return ("left" if a < b else "right") if lower_is_better else ("left" if a > b else "right")


def platform_compare(db: Session, ctx: AuthContext, lang: str, focus: str = "all") -> Answer:
    from app.services.ads import platform_split

    ads = _ads(db)
    counts = platform_counts(_leads_out(db, ctx))  # = the Leads page's Facebook / Instagram tab counts
    lead_fb, lead_ig, unknown_ad_leads = counts["facebook"], counts["instagram"], counts["facebook_unrecorded"]
    cards: list[Card] = []
    split = platform_split.split([(a.ad_id, a.breakdowns) for a in ads], platform_split.lead_counts(db, [a.ad_id for a in ads])) if ads else None
    has_split = bool(split and (split["facebook"]["impressions"] or split["instagram"]["impressions"] or split["facebook"]["spend"] or split["instagram"]["spend"]))
    rows = []
    if has_split:
        f, i = split["facebook"], split["instagram"]
        rows += [
            {"label": L(lang, "Ad spend", "Ad kharcha"), "left": inr(f["spend"]), "right": inr(i["spend"]), "better": None,
             "lv": f["spend"], "rv": i["spend"]},
            {"label": "Impressions", "left": num(f["impressions"]), "right": num(i["impressions"]), "better": _better(f["impressions"], i["impressions"]),
             "lv": f["impressions"], "rv": i["impressions"]},
            {"label": "CTR", "left": pct(f["ctr"]), "right": pct(i["ctr"]), "better": _better(f["ctr"], i["ctr"]), "lv": f["ctr"] or 0, "rv": i["ctr"] or 0},
            {"label": L(lang, "Ad leads", "Ad leads"), "left": f"{f['leads']:,}", "right": f"{i['leads']:,}", "better": _better(f["leads"], i["leads"]),
             "lv": f["leads"], "rv": i["leads"]},
            {"label": L(lang, "Cost per lead", "Per lead kharcha"), "left": inr(f["cpl"]), "right": inr(i["cpl"]),
             "better": _better(f["cpl"], i["cpl"], lower_is_better=True), "lv": f["cpl"] or 0, "rv": i["cpl"] or 0},
        ]
    rows.append({"label": L(lang, "All leads", "Saari leads"), "left": f"{lead_fb:,}", "right": f"{lead_ig:,}", "better": _better(lead_fb, lead_ig),
                 "lv": lead_fb, "rv": lead_ig, **({"hint": "Facebook " + facebook_split_text(lang, counts)} if unknown_ad_leads else {})})
    organic = _organic(db)
    if organic["facebook"]["posts"] or organic["instagram"]["posts"]:
        fo, io = organic["facebook"], organic["instagram"]
        rows.append({"label": L(lang, "Posts (30 days)", "Posts (30 din)"), "left": f"{fo['posts']}", "right": f"{io['posts']}", "better": None,
                     "lv": fo["posts"], "rv": io["posts"]})
        rows.append({"label": L(lang, "Engagement per post", "Har post ka engagement"), "left": num(fo["per_post"]), "right": num(io["per_post"]),
                     "better": _better(fo["per_post"], io["per_post"]), "lv": fo["per_post"] or 0, "rv": io["per_post"] or 0})
    wins = Counter(r["better"] for r in rows if r["better"])
    winner = "facebook" if wins["left"] > wins["right"] else "instagram" if wins["right"] > wins["left"] else None
    if has_split and split["facebook"]["cpl"] and split["instagram"]["cpl"]:  # cost per lead decides when both have one
        winner = "facebook" if split["facebook"]["cpl"] < split["instagram"]["cpl"] else "instagram"
    name = {"facebook": "Facebook", "instagram": "Instagram"}.get(winner or "", "")
    if focus == "spend":
        if has_split:
            f, i = split["facebook"], split["instagram"]
            text = L(lang, f"Meta ad spend: Facebook {inr(f['spend'])}, Instagram {inr(i['spend'])}."
                           + (f" Cheaper leads on {name}." if winner and f["cpl"] and i["cpl"] else ""),
                     f"Meta ad kharcha: Facebook {inr(f['spend'])}, Instagram {inr(i['spend'])}."
                           + (f" {name} par leads sasti hain." if winner and f["cpl"] and i["cpl"] else ""),
                     f"Meta ऐड खर्च: फेसबुक {inr(f['spend'])}, इंस्टाग्राम {inr(i['spend'])}.")
        else:
            text = L(lang, "There is no Facebook / Instagram spend split yet.", "Facebook / Instagram kharche ka split abhi nahi hai.")
    else:
        text = (L(lang, f"{name} is doing better overall" + (" (lower cost per lead)." if has_split and split[winner]["cpl"] else "."),
                  f"Overall {name} behtar chal raha hai" + (" (per lead kharcha kam)." if has_split and split[winner]["cpl"] else "."),
                  f"कुल मिलाकर {name} बेहतर चल रहा है.") if winner
                else L(lang, "Facebook and Instagram are level on what NADIA can measure.", "Jo NADIA naap sakti hai usmein Facebook aur Instagram barabar hain."))
    cards.append({"type": "compare", "title": L(lang, "Facebook vs Instagram", "Facebook vs Instagram"), "left": "Facebook", "right": "Instagram",
                  "rows": rows, "winner": winner,
                  "note": L(lang, "Messenger and Audience Network count as Facebook. Spend split comes from Meta's placement breakdown.",
                            "Messenger aur Audience Network Facebook mein gine gaye hain.")})
    if not ads:
        cards.append(no_ads_notice(lang))
    elif not has_split:
        cards.append({"type": "notice", "tone": "info", "path": "/ads",
                      "title": L(lang, "No placement breakdown yet", "Placement breakdown abhi nahi"),
                      "text": L(lang, "The synced ads have no Facebook/Instagram placement data (no delivery yet, or the sync ran "
                                      "before breakdowns). Run an ads sync after the ads deliver.",
                                "Synced ads mein Facebook/Instagram placement data nahi hai. Ads deliver hone ke baad sync chalao.")})
    if unknown_ad_leads:
        cards.append({"type": "notice", "tone": "info", "path": "/leads",
                      "title": L(lang, f"Facebook {facebook_split_text(lang, counts)}", f"Facebook {facebook_split_text(lang, counts)}"),
                      "text": L(lang, f"Meta did not record Facebook or Instagram for {unknown_ad_leads:,} Meta-ad leads. They are counted "
                                      "under Facebook, as on the Leads page (the ads run from the Bank Sakhi Facebook Page), so the "
                                      "per-platform cost per lead is approximate.",
                                f"{unknown_ad_leads:,} Meta-ad leads ka platform Meta ne record nahi kiya. Leads page ki tarah yeh "
                                "Facebook mein gine gaye hain (ads Bank Sakhi Facebook Page se chalte hain), isliye har platform ka "
                                "per lead kharcha andaaza hai.")})
    return text, cards


def spend_summary(db: Session, ctx: AuthContext, lang: str) -> Answer:
    rows = _ad_rows(db)
    if not rows:
        return L(lang, "No Meta ads are synced yet, so there is no spend to show.", "Meta ads sync nahi hue, kharcha dikhane ko nahi."), [no_ads_notice(lang)]
    text, cards = platform_compare(db, ctx, lang, focus="spend")
    total = sum(r["spend"] for r in rows)
    leads = sum(r["leads"] for r in rows)
    cards.insert(0, {"type": "stats", "title": L(lang, "Meta ads, all time synced", "Meta ads, ab tak"), "tiles": [
        {"label": L(lang, "Total spend", "Kul kharcha"), "value": inr(total), "tone": "gold"},
        {"label": L(lang, "Ad leads"), "value": f"{leads:,}", "tone": "green"},
        {"label": "CPL", "value": inr(total / leads if leads else None), "tone": "blue"},
        {"label": L(lang, "Ads"), "value": f"{len(rows):,}", "tone": "muted"}]})
    return text, cards


# ------------------------------------------------------------------------------------------------ organic posts
def top_posts(db: Session, lang: str, days: int = 30) -> Answer:
    from app.models import FacebookPost, InstagramMedia

    since = utcnow() - timedelta(days=days)
    fb = [(p.message or "(no text)", (p.likes or 0) + (p.comments or 0) + (p.shares or 0), "Facebook")
          for p in db.scalars(select(FacebookPost).where(FacebookPost.created_time >= since))]
    ig = [(m.caption or "(no caption)", (m.like_count or 0) + (m.comments_count or 0), "Instagram")
          for m in db.scalars(select(InstagramMedia).where(InstagramMedia.posted_at >= since, InstagramMedia.removed_at.is_(None)))]
    every = sorted(fb + ig, key=lambda x: -x[1])[:6]
    if not every:
        return (L(lang, f"No Facebook or Instagram posts in the last {days} days are synced.", f"Pichhle {days} din ki koi post sync nahi hai."),
                [{"type": "notice", "tone": "info", "path": "/accounts", "title": L(lang, "No posts synced", "Koi post sync nahi"),
                  "text": L(lang, "Connect the Facebook Page and Instagram account under Accounts and let them sync.",
                            "Accounts mein Facebook Page aur Instagram account connect karke sync hone do.")}])
    best = every[0]
    text = L(lang, f"Top post of the last {days} days is on {best[2]} with {best[1]:,} likes, comments and shares.",
             f"Pichhle {days} din ki top post {best[2]} par hai: {best[1]:,} likes, comments, shares.")
    return text, [_ranking(L(lang, f"Top posts, last {days} days", f"Top posts, pichhle {days} din"), "engagement",
                           [((t[:70] + "…") if len(t) > 70 else t, float(e), f"{e:,}", s) for t, e, s in every])]


# ------------------------------------------------------------------------------------------------ agents
def agent_states(db: Session, workspace_id: str) -> list[dict[str, Any]]:
    """Light status (no source checks): not built / on / off / paused, from the registry and the agents table."""
    from app.agents.registry import AGENTS
    from app.models import Agent

    rows = {a.key: a for a in db.scalars(select(Agent))}
    out = []
    for key, agent in AGENTS.items():
        row = rows.get(key)
        enabled = row.enabled if row is not None else bool(getattr(agent, "default_enabled", False))
        state = ("not_built" if not agent.implemented else "paused" if row is not None and row.paused_reason
                 else "on" if enabled else "off")
        out.append({"key": key, "title": agent.title, "description": agent.description, "state": state,
                    "implemented": bool(agent.implemented), "last_run_at": row.last_run_at.isoformat() if row and row.last_run_at else None})
    return out


def agents_answer(db: Session, ctx: AuthContext, lang: str) -> Answer:
    items = agent_states(db, ctx.workspace_id)
    on = sum(1 for a in items if a["state"] == "on")
    text = L(lang, f"{on} of {len(items)} agents are on.", f"{len(items)} mein se {on} agents ON hain.", f"{len(items)} में से {on} एजेंट चालू हैं.")
    return text, [{"type": "agents", "items": items, "canManage": ctx.can("settings:manage")},
                  {"type": "link", "path": "/agents", "label": L(lang, "Open Agents", "Agents kholo")}]


# ------------------------------------------------------------------------------------------------ creative
def creative_templates(lang: str, angle: str | None = None, language: str | None = None) -> Answer:
    from app.agents.creative_studio import DEFAULT_TEMPLATES

    items = [t for t in DEFAULT_TEMPLATES if (not angle or t["angle"] == angle) and (not language or t["language"] == language)] or list(DEFAULT_TEMPLATES)
    text = L(lang, "These are the approved ad copy templates (already brand-checked). Ask “write new captions” for fresh ideas from Claude.",
             "Yeh approved ad copy templates hain (brand-checked). Naye ideas ke liye “naye captions likho” bolo, Claude likhega.")
    return text, [{"type": "creative", "items": [{k: t.get(k) for k in ("angle", "language", "headline", "primaryText", "description", "ctaText")}
                                                  for t in items[:6]]}]


# ------------------------------------------------------------------------------------------------ overview / snapshot
def snapshot(db: Session, ctx: AuthContext) -> dict[str, Any]:
    """Small numbers block: welcome screen tiles and the Claude prompt's live summary."""
    out = _leads_out(db, ctx)
    leads = list(out.items)
    counts = platform_counts(out)
    rows = _ad_rows(db)
    agents = agent_states(db, ctx.workspace_id)
    by_campaign = Counter(c for c in (lead_campaign(i) for i in leads) if c)
    spend = sum(r["spend"] for r in rows)
    ad_leads = sum(r["leads"] for r in rows)
    best_ad = max(rows, key=lambda r: r["leads"], default=None)
    return {
        "leads": counts["all"], "leads_facebook": counts["facebook"], "leads_facebook_unrecorded": counts["facebook_unrecorded"],
        "leads_instagram": counts["instagram"], "leads_kiosk": counts["kiosk"],
        "qualified": sum(1 for i in leads if i.qualification_status in ("sbi_strong", "esaf_strong")),
        "top_campaigns": by_campaign.most_common(3), "ads": len(rows), "ads_delivered": sum(1 for r in rows if r["impressions"] > 0),
        "spend": round(spend, 2), "ad_leads": ad_leads, "cpl": round(spend / ad_leads, 2) if ad_leads else None,
        "best_ad": {"name": best_ad["ad"], "leads": best_ad["leads"], "cpl": best_ad["cpl"]} if best_ad and best_ad["leads"] else None,
        "agents_on": sum(1 for a in agents if a["state"] == "on"), "agents_total": len(agents),
    }


def overview(db: Session, ctx: AuthContext, lang: str) -> Answer:
    s = snapshot(db, ctx)
    text = L(lang, f"{s['leads']:,} leads in NADIA; Meta spend {inr(s['spend'])}; {s['agents_on']} agents on.",
             f"NADIA mein {s['leads']:,} leads; Meta kharcha {inr(s['spend'])}; {s['agents_on']} agents ON.")
    return text, [{"type": "stats", "title": L(lang, "NADIA right now", "NADIA abhi"), "tiles": [
        {"label": L(lang, "Leads"), "value": f"{s['leads']:,}", "tone": "gold"},
        {"label": L(lang, "Strongly qualified", "Strong qualified"), "value": f"{s['qualified']:,}", "tone": "green"},
        {"label": L(lang, "Meta spend", "Meta kharcha"), "value": inr(s["spend"]), "tone": "blue"},
        {"label": "CPL", "value": inr(s["cpl"]), "tone": "pink"},
        {"label": L(lang, "Ads delivered"), "value": f"{s['ads_delivered']}/{s['ads']}", "tone": "muted"},
        {"label": L(lang, "Agents on", "Agents ON"), "value": f"{s['agents_on']}/{s['agents_total']}", "tone": "muted"}]}]
