"""Campaign / ad set attribution of Meta lead-form leads (P1-17, AC-P1-17b).

Rules (one place, used by the full sync, the ``leadgen`` webhook and the backfill):

* Only Meta *provider* ids are stored (``meta_campaign_id``, ``meta_adset_id``); NADIA's own campaign ids are resolved
  separately and never written here.
* Meta's lead object is authoritative: when it names a campaign (``campaign_id``) or ad set (``adset_id``), that value is
  stored (``campaign_attribution = "lead"``). Meta returns these fields only when they are requested and the token may
  read them (business credential path); whether every form returns them is not verified live (Kind M).
* Otherwise the campaign may come from the stored ad the lead is assigned to (``ads_meta_ads.campaign_id`` of the same
  workspace, matched by Meta ad id — never by name): ``campaign_attribution = "ad"``. A value Meta's lead object gave is
  never replaced by an ad-derived one.
* The ad set is **never** derived: NADIA does not store ad sets (P1-15), so without Meta's lead field it stays NULL.
* A missing or malformed value never erases a stored one (out-of-order and thinner reads keep what is known).
* Organic leads (Meta ``is_organic``) have no ad, campaign or ad set: nothing is set for them.
"""

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import AdsLead

_META_ID = re.compile(r"[0-9]{1,64}")


def meta_id(value: object) -> str | None:
    """A Meta numeric id as a string, or None (empty, "0", or anything that is not a plain id)."""
    if value is None or isinstance(value, bool):
        return None
    candidate = str(value).strip()
    if not _META_ID.fullmatch(candidate) or candidate.strip("0") == "":
        return None
    return candidate


def apply(row: AdsLead, *, lead_campaign_id: object = None, lead_adset_id: object = None, ad_campaign_id: object = None,
          lead_ad_id: object = None) -> None:
    """Fill the lead's attribution from what this read knows. Never blanks a stored value."""
    ad = meta_id(lead_ad_id)
    if ad is not None:
        row.meta_ad_id = ad  # Meta's own lead object named this ad (ADS-LEADS-CAP)
    from_lead = meta_id(lead_campaign_id)
    if from_lead is not None:
        row.meta_campaign_id, row.campaign_attribution = from_lead, "lead"
    elif row.campaign_attribution != "lead":
        from_ad = meta_id(ad_campaign_id)
        if from_ad is not None:
            row.meta_campaign_id, row.campaign_attribution = from_ad, "ad"
    adset = meta_id(lead_adset_id)
    if adset is not None:
        row.meta_adset_id = adset


# Same statement as the Unit 9 migration's backfill. Idempotent: only rows without a campaign are touched, the join is
# on workspace AND Meta ad id (never across workspaces, never by name), and ids that are not plain Meta ids are skipped.
BACKFILL_SQL = """
UPDATE ads_leads AS l
   SET meta_campaign_id = a.campaign_id, campaign_attribution = 'ad'
  FROM ads_meta_ads AS a
 WHERE l.meta_campaign_id IS NULL
   AND l.ad_id IS NOT NULL
   AND a.workspace_id = l.workspace_id
   AND a.ad_id = l.ad_id
   AND a.campaign_id ~ '^[0-9]{1,64}$'
   AND a.campaign_id !~ '^0+$'
"""


def backfill(db: Session) -> int:
    """Attribute stored leads to the campaign of their stored ad (no Meta call). Returns the number of rows changed;
    running it again changes nothing."""
    return db.execute(text(BACKFILL_SQL)).rowcount or 0
