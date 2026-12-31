# Advertising safety (Unit 5)

How NADIA changes ads on Meta, and what it refuses to do. Scope: Ad Studio drafts (the Eko Kiosk recruitment ads), the campaigns linked to them, and the ads agents. Everything here is tested against a **simulated** Meta (`httpx.MockTransport`); see "Not verified live" at the end.

## Operation journal (P0-2, ADS-R)

Every Meta write — publish, activate, pause, resume, budget, rename — is an **operation** (`ads_operations`), recorded **before** anything is sent and committed, then completed with Meta's answer.

| State | Meaning |
| --- | --- |
| `pending` / `in_progress` | Recorded; being sent. A request or worker that dies leaves it `pending`; after the 10-minute lease the maintenance task turns it into `unknown` (never a retry). |
| `confirmed` | Meta confirmed it (an answer, or a read-back / lookup with enough evidence). Statuses are read back after every status change. |
| `rejected` | Not applied, on definite evidence: Meta refused it (`provider_rejected`), NADIA never sent it (`not_sent`, `credential_changed`), or a publish stopped after a step NADIA found by its reference (`partial`: nothing after that step was ever sent). Never inferred from the passage of time. |
| `unknown` | Sent but never confirmed (timeout, dropped connection, 5xx, interrupted worker). **Never resent**, never shown as success or failure. |
| `reconciliation_required` | Automatic checks could not decide; a person must. |
| `manually_resolved` | An Owner/Admin recorded what Meta Ads Manager shows (human evidence, audited, never shown as Meta's). |

- **One open operation per ad** (partial unique index on `(workspace_id, target_key)`): double clicks, concurrent requests, duplicate deliveries and anything while an outcome is unknown get `409 operation_in_progress` / `409 operation_unresolved`, before any Meta call.
- **Idempotency keys** (`Idempotency-Key` header; agents use their action id): the same key + the same intent returns the recorded outcome without sending; the same key with a different intent is `422 idempotency_key_reused`. The fingerprint covers the client's intent only, never derived state. Meta documents no idempotency key for these calls, so none is sent.
- **Credential fencing:** the operation records the credential kind, generation and ad account. Sending locks the credential row first (business `FOR UPDATE` / Instagram connection `FOR SHARE`), then the draft, then the operation; if the credential changed since the intent was recorded, nothing is sent (`credential_changed`).
- **One key per provider object tree (canonical identity):** an operation on a synced ad or campaign that NADIA published uses the publishing draft's key (`draft:<id>`); otherwise `meta_campaign:<id>`. So the same Meta tree cannot be changed through two entry points (draft, synced ad, agent, background) at once, nor while an outcome is unknown.
- **Checks at execution time:** right before sending, NADIA re-checks that the workspace is still live, the member (or the approving member of an agent action) still has `ads:manage` and is active, the credential is unchanged, and (for spend-enabling changes) the spending limit still allows it. Otherwise the operation ends `rejected / not_sent` and nothing is sent.
- **Publish references:** created objects carry the operation reference in their names (`… [N1a2b3c4d5e]`) so a lookup can find an object whose create answer never arrived.

### Reconciliation (read-only)

"Check with Meta" (`POST /ads/studio/operations/{id}/reconcile`, Owner/Admin) and the maintenance task use a **read-only client** (any write is refused before it is built):

- status changes: read the known objects' `status` / `effective_status`. All at the target → `confirmed`. All still at the previous value, or only some objects changed, **10 minutes or more** after the attempt → `reconciliation_required` (per-object state kept): Meta documents no deadline after which an accepted write can no longer apply, so the previous value is evidence for a person, never proof of failure, and the target stays blocked (no second write can collide with a late execution). Before 10 minutes → stays `unknown`.
- budget / rename: read the ad set's `daily_budget` / the campaign's `name` the same way: the requested value → `confirmed`; the previous value or a third value → a person decides.
- publish: look up the step whose answer never arrived by its reference under its parent. Exactly one match → that step is `confirmed`; if it was the ad, the publish completed (paused), otherwise it stopped there (`partial`, objects paused, nothing after them sent). **Several matches** → `reconciliation_required` with every id (duplicate). **No match is not proof that nothing was created** (eventual consistency, filters): the operation stays `unknown`. Lead forms and image uploads cannot be searched by name: a person decides.
- unavailable lookups, a different credential or ad account → never decide; after 5 inconclusive checks → `reconciliation_required`.

Unit 4 `unresolved` drafts were carried into the journal by the migration (`reconciliation_required`, evidence copied).

## Provider-backed controls (P0-1)

- `POST /ads/studio/drafts/{id}/delivery {status: paused}` pauses the **campaign** on Meta (stops all spending); `{status: active, confirmDailyBudget}` resumes (campaign, ad set and ad), with eligibility. `POST /ads/studio/drafts/{id}/activate` is the first start.
- NADIA's draft and campaign statuses change **only after Meta confirmed** (or a person recorded) the change. The interface shows three statuses: in NADIA (desired), on Meta (set: `status`) and on Meta (delivering: `effective_status`), with the time they were read; "Not confirmed" when unknown.
- A NADIA campaign linked to a published ad (`meta.managedByMeta`) refuses local status changes (`409 managed_by_meta`); `POST /campaigns/{id}/meta-status` goes through Meta. Bulk resume of such campaigns is refused in the interface: starting spend is confirmed on the ad itself.
- **Duplication** (`POST /ads/studio/drafts/{id}/duplicate`, `POST /campaigns/{id}/duplicate`) creates a **local dry run**: no Meta object, no Meta ids, no results, and no special-category declaration are copied. Publishing the copy is a separate, authorized action.
- **Agents** (`pause_ad`, `resume_ad`, `change_budget`) use the same controls with the workspace's own credential (P1-16): pause only ads the workspace owns (Ad Studio, or its own sync under its selected ad account); resume and budget changes only for Ad Studio ads, with eligibility; never an arbitrary Meta ad.

## Account health and spending eligibility (P0-3, D-11)

`GET /ads/studio/drafts/{id}/eligibility?action=` and every spend-enabling action run one central check; **eligible only if every required check is `ok`** (unknown blocks):

| Check | Source |
| --- | --- |
| workspace is live | `workspaces.is_demo` |
| credential connected, decryptable, current, task ADVERTISE/MANAGE, granular `ads_management` | business connection / Instagram connection / bound server credential |
| scheduled credential verdict not negative | `credential_health` (Unit 4) |
| `account_status` = 1 (ACTIVE); anything else blocks, `disable_reason` shown | Meta ad account (live read) |
| spend cap not reached (`amount_spent` < `spend_cap`, Meta's own units; 0 = no cap) | Meta ad account |
| currency INR | Meta ad account |
| Page / Instagram identity selected (publish) | business connection |
| objective combination supported, special ad category declared and its restrictions met | draft |
| no open operation on the ad | journal |
| daily budget ≤ workspace limit, and the workspace aggregate stays within it (activate, resume, budget increase) | `ads_spending_policies` (unset ⇒ blocked) |

Four different limits, not to be confused:

| Limit | What it caps | Where |
| --- | --- | --- |
| Per operation / per ad | the ad's daily budget ≤ the workspace limit | eligibility, re-checked at execution |
| Per campaign | a budget change never above the budget the draft was created with (draft guardrail) | budget changes |
| **Workspace aggregate** | the sum of the **configured daily budgets** of NADIA-managed ads that are or may be running (active; an open activate / resume; any open operation started while the ad was active, so an **unconfirmed pause releases nothing**; an activation or resume that ended `partial`; the higher of current and requested budget for an open budget change) plus the new one ≤ the workspace limit. Lowering the limit stops nothing that is already running; admissions are serialized per workspace (transaction advisory lock, never held across a Meta call) | eligibility + admission |
| Actual spend | **not enforced by NADIA.** Meta's reported spend counts only through the ad account's own spend cap (`spend_cap` / `amount_spent` check). Ads not published by NADIA are not in the aggregate | — |

Payment-method details (`funding_source_details`) need extra Meta access and are not read; payment problems show in `account_status` (UNSETTLED, grace period). Pausing is never blocked by spending checks.

## Objective compatibility (P0-9)

Source: Marketing API reference, campaign `#odax-mapping` and ad set objects, read 15 Dec 2026 for `META_ADS_API_VERSION` v26.0 (<https://developers.facebook.com/docs/marketing-api/reference/ad-campaign-group/>). The backend is authoritative (`services/ads/studio/compatibility.py`); the wizard reads the same table from `GET /ads/studio/options` (`compatibility`).

| Objective | Destination | Status | Meta objective | Optimisation | Billing | Destination type | Promoted object |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Leads | Meta lead form | supported | OUTCOME_LEADS | LEAD_GENERATION | IMPRESSIONS | ON_AD | `page_id` |
| Leads | Website, pixel set | supported | OUTCOME_LEADS | OFFSITE_CONVERSIONS | IMPRESSIONS | — | `pixel_id` + `custom_event_type: LEAD` |
| Leads | Website, no pixel | not implemented | — | (Leads + LINK_CLICKS is not documented) | | | |
| Traffic | Website | supported | OUTCOME_TRAFFIC | LINK_CLICKS | IMPRESSIONS | — | — |
| Awareness | Website | supported | OUTCOME_AWARENESS | REACH | IMPRESSIONS | — | `page_id` |
| Engagement, Sales | any | not implemented | | | | | |
| anything but Leads | Meta lead form | unsupported | | | | | |

Before Unit 5 NADIA built Leads → website as `LINK_CLICKS` and Traffic + pixel as `OFFSITE_CONVERSIONS`; neither is a documented combination, and both are now refused or corrected. NADIA does not claim Ads Manager parity.

## Special ad categories (X-13) and decision D-12

Meta requires every campaign to declare `special_ad_categories` (`NONE` when none applies) and a `special_ad_category_country` when one does (<https://developers.facebook.com/docs/marketing-api/audiences/special-ad-category/>). For housing, employment and financial products and services the validator enforces, before any call: age 18–65+, no gender narrowing, no PIN codes or sub-city locations, no location exclusion, location radius at least 15 miles (24.2 km; India is not named, the stricter documented minimum is used), no detailed / custom audiences. Social issues / elections / politics is refused (separate Meta authorization, not built).

**D-12 is pending.** NADIA does not decide whether the SBI CSP / ESAF Banking Touch Point recruitment ads are financial products and services, employment or neither. Until Eko decides, an Owner or Admin must declare the category for each ad (audited, with a statement) before it can be published or started; an undeclared ad is shown as such and cannot spend. Meta also documents an ad-set field `regional_regulated_categories` (`INDIA_FINSERV` for ad sets targeting India); it is an input to D-12 and is not sent.

## Demonstration workspaces (DEMO-2)

In a demo workspace every Meta write path NADIA has is refused, whatever triggers it (person, agent, worker, retry, webhook), and the tests cover each path: posts, scheduled posts, comment replies / hides / deletes, webhook (un)subscriptions, every advertising write. Refused at the initiating side (`409 demo_workspace`, `simulated: false`) and at the provider boundary. Local planning (drafts, dry-run payloads, duplicates, declarations, NADIA-only campaign statuses) keeps working; nothing simulated is presented as a Meta result. Operations that cannot be supported in demo mode: publishing, starting, pausing and editing ads; Facebook / Instagram posting and comment moderation; webhook subscription changes (a disconnect in a demo workspace leaves Meta's subscription as it is). OAuth connections still store credentials (no customer asset is changed by a token exchange).

## Metric provenance (X-12)

Every ad metric the API returns (spend, impressions, reach, clicks, CTR, CPC, CPM, frequency, leads, cost per lead,
quality rate, pincode estimates …) is defined in [docs/METRICS.md](METRICS.md), section 4: its Meta source, formula,
period, whether it may be summed, and what null means. `backend/tests/test_metrics_doc.py` fails when an ad metric field
is added without an entry there. Known accuracy issues in the existing ad metrics (reach summed across campaigns, two
CTR definitions, missing values stored as 0, campaign-level "ad" metrics, …) are listed in METRICS.md §5 (M-16 to M-29)
and tracked as METRICS-1. No ad behaviour changed in Unit 10.

## Full hierarchy and daily history (ADS-DATA-1)

The legacy pull (`meta/all_ads.py`, one record per campaign, lifetime numbers) is unchanged and still feeds the existing
reports. Beside it, every Meta sync now also runs `app/services/ads/hierarchy.py` (inside a SAVEPOINT after the legacy
pull; an error there never fails the sync and is recorded per ad account):

- **Every object.** `act_<id>/campaigns`, `act_<id>/adsets` and `act_<id>/ads`, all pages (`paging.cursors.after`),
  into `ads_entities`. Campaigns without ads are kept. A list longer than `MAX_PAGES` (50 × 200) is stored as far as it
  was read and the account is marked `partial`.
- **Daily insights at four levels.** `act_<id>/insights` with `level` = account / campaign / adset / ad,
  `time_increment=1` and `time_range`, into `ads_insights_daily` (one row per object per day). A re-read of a window
  replaces its days (idempotent); a failed or truncated read never deletes stored days.
- **Backfill and resume.** Default 90 days back, read oldest first in 30-day windows, at most four windows a run; the
  last 3 days are always read again. `ads_data_sync_states.insights_through` advances only over contiguous windows, so a
  failure is retried next run and never leaves a silent gap.
- **States.** Per ad account: `never`, `complete`, `partial` (some page or level failed, the rest is stored), `failed`
  (nothing read), and `stale` (derived: no complete sync for 26 hours). Ranges report `coverage` = full / partial / none.
- **Non-additive numbers.** Reach is kept per day and returned only for a one-day range; ratios (CTR, CPC, CPM, CPL)
  are computed from summed numerators and denominators. See METRICS.md, RangeMetricsOut.
- **API and page.** `GET /api/v1/ads/data` (one level, `since`/`until`, `parentId`) and `GET /api/v1/ads/data/{level}/{id}`
  (daily series), read-only for every signed-in role; Ads → Campaign data in the app.

Mock-tested only (synthetic ids). To verify on the sandbox ad account before trusting the numbers: the field names
returned with `level=adset`/`level=ad`, cursor paging on insights, the time zone of `date_start`, and that account
spend equals the sum of campaign spend within Meta's rounding (AC-P1-14c).

## Wave 0 write policy (B1–B4, B6–B8)

One check, `authorize_ad_write()` in `app/services/ads/write_policy.py`, runs **when an ad change is recorded and again right before it is sent** (so work queued before a setting changed cannot run afterwards). It refuses with `ad_write_refused` (409) and sends nothing when:

- **Read-only / demo (B5):** `NADIA_INTEGRATION_MODE=read_only`, or a demonstration workspace.
- **Credential (B7, B8):** with a workspace business connection, the target ad account must be the one selected in Facebook settings, for the Facebook and the Instagram token alike (the server's `META_ADS_PUBLISH_ACCOUNT_ID` is used only when the workspace has no business identity). Writes with the business token also need `ads_management` (and, when Meta lists granular scopes, for that account) and the ADVERTISE or MANAGE task. **An empty task list is refused** (`tasks_unknown`): NADIA cannot confirm the task. Reads are unaffected.
- **External campaigns (B2, B3):** a campaign or ad that no NADIA operation created (made in Ads Manager, or ids a person recorded as *external*) follows the workspace setting `workspaces.external_ads_control`: `off` (default, nothing), `pause_only` (pause only), `full` (pause, activate, resume, budget, rename; the spending checks still apply). Only the Owner changes it (`PUT /api/v1/ads/studio/external-control`, audited). Agents never resume an external ad. NADIA never deletes ads.
- **Outstanding balance (Ads dashboard card):** `GET /api/v1/ads/studio/account-balance` reads the selected ad account once (GET only: `balance`, `amount_spent`, `currency`, `is_prepay_account`) and returns the amount due in rupees, NADIA's GST estimate (`ADS_GST_PERCENT`, default 18, INR accounts only) and the total. Meta's docs give no unit for `balance`; NADIA assumes minor units (paise), like `spend_cap`. The GST and total are labelled an estimate to check against the Meta invoice. Meta unreadable ⇒ `available: false` with a reason, never 0; a demonstration workspace gets sample figures (`sample: true`). Field notes: docs/METRICS.md, `AdAccountBalanceOut`.
- **Member (B4):** the requesting member, or the member who approved an agent action (`decided_by`, also on the worker path), must still be active, in the workspace and hold `ads:manage`. An agent action nobody approved is refused (`no_approver`).

**Manual ids (B1).** When a person records the ids of a publish whose outcome was unknown, NADIA reads each object from Meta (GET only) and refuses (`provider_ids_rejected`, 422; nothing recorded) unless: every object is in the operation's ad account; the ad belongs to the given ad set, campaign and creative, and the ad set to the campaign; and each new object's name carries the operation's `[reference]`. Objects without the reference can be recorded only when the person marks them *external*; from then on the draft follows the external setting. The read-back is stored as evidence.

**Post deletion (B6).** A Page post that any stored ad uses (its creative's `effective_object_story_id` / `object_story_id`) is never deleted (`post_used_by_ad`). A post NADIA did not create needs `external_ads_control = full` and the typed confirmation `DELETE`. Not done: a live read of the post's promotion status before deleting (the Graph field is unverified); ads not yet synced are not seen.

**Studio metrics (M-17, M-19, M-27).** Lead counts use the larger of `lead` and `onsite_conversion.lead_grouped` everywhere (`lead_actions.py`). Studio insights are lifetime totals (`date_preset=maximum`) and say so; no row from Meta → `unavailable`, never zeros. The daily-limit check reads `date_preset=today` and accepts the row only when its dates equal today in the ad account's time zone; otherwise it is `unavailable` and no budget increase is advised.

## Several ads, one budget

**Several ads in one draft.** A draft can hold up to 4 ads (`MAX_ADS`, `app/services/ads/studio/multi.py`) in its one ad set, so they share one budget. Ad 1 is the draft's own words and picture; ads 2–4 are `PUT /api/v1/ads/studio/drafts/{id}/ads` (or `extraAds` on `POST /drafts`) and `PUT|GET|DELETE /drafts/{id}/ads/{position}/image` (table `ads_studio_ad_images`, migration `c3e5a7b9d1f4`; an ad without its own picture uses ad 1's). The link and URL parameters are shared. Publishing creates one creative and one ad per entry, all PAUSED, in the one operation (journal and idempotency unchanged; ids `ad_id`, `ad_id_2`…`ad_id_4`). Pause pauses the campaign (every ad stops); start and resume set every object ACTIVE after the usual confirmation and checks. A draft with one ad works exactly as before. Duplicating a draft copies ads 2–4 and their pictures.

**Add to an existing campaign** (`/campaigns/add-ads`). Adds 1–4 new ads to an ad set that already runs on Meta (for example *ESAF - Agent Leads*), under that ad set's own budget. NADIA never edits the campaign or the ad set.

1. `GET /api/v1/ads/studio/existing-targets` lists the synced campaigns and ad sets (`ads_entities`, no Meta call) with the workspace's `externalAdsControl`.
2. `GET /api/v1/ads/studio/existing-targets/{ad_set_id}` reads the ad set, its campaign and its ads **live** (GET only, read-only client; a demonstration workspace is refused before any call). It returns the budget read-only (`dailyBudget`; a lifetime budget is spread as `budget_remaining` ÷ days left), the active-ad count and `supported`/`reason`. Only website ad sets are supported; ON_AD (Instant Form), deleted or archived ad sets, and OFFSITE_CONVERSIONS without a pixel are refused. More than 4 ads sharing the budget gives a warning (the owner's rule, not Meta's; Meta allows 50 ads per ad set).
3. `POST /api/v1/ads/studio/drafts/existing` saves a dry-run draft (`brief.target` holds what was read; nothing is sent to Meta).
4. On the draft: pictures, and the special ad category, which must match the campaign's (`category_mismatch`).
5. Publish: write-policy action **`create_ad`**, allowed only when `external_ads_control = full` for an external campaign (audited like every write; `off` and `pause_only` refuse with `external_not_allowed`). Just before sending (publish and start), NADIA reads the ad set again and refuses (`existing_ad_set_refused`: `ad_set_changed` or `no_longer_fits`) if its campaign, budget, destination, optimisation goal, promoted object or special ad categories changed, or it no longer fits (for example deleted or archived). Only creatives and ads are created, PAUSED (no campaign or ad set POST).
6. Start: the activate action asks the person to confirm the shared daily budget (`confirm_daily_budget`), then runs the spending checks, eligibility (shared exposure is counted once) and compliance, and sets only the new ads ACTIVE. Pause pauses only the new ads. Budget and rename are refused (`existing_ad_set`): change them in Ads Manager.

When the setting is not Full, the add-ads page and the draft show the Owner's steps and the "Campaigns created in Ads Manager" card. Every other rule stays: read-only and integration mode, demonstration workspaces never call Meta, `ads:manage`, credential snapshots, special ad categories.

Meta Marketing API pages read 2026-12-29: ad https://developers.facebook.com/docs/marketing-api/reference/adgroup/, creating ads (only ACTIVE or PAUSED at creation; 50 ads per ad set) https://developers.facebook.com/docs/marketing-api/reference/ad-account/ads/, ad set https://developers.facebook.com/docs/marketing-api/reference/ad-campaign/ (the page loaded truncated), campaign https://developers.facebook.com/docs/marketing-api/reference/ad-campaign-group/, an ad set's ads https://developers.facebook.com/docs/marketing-api/reference/ad-campaign/ads/, creative https://developers.facebook.com/docs/marketing-api/reference/ad-creative/. Not verified: `limit=100` on the ads edge; reading `targeting` from the ad set; INR budgets in paise (÷100); `url_tags` on the ad (kept from before; the docs list it as a creative field).

## State targeting

**What it does.** The Ad Studio "Where and who" step has a **States** picker with all 28 states and 8 union territories
(official names, `INDIAN_STATES` in `app/services/ads/studio/targeting.py` and `frontend/src/features/ad-studio/states.ts`).
The picker is a card with a search box, chips grouped by region (North, West, Central, East, North-East, South; each
region can be picked whole), a picked count and a callout explaining the rule; the district chips are grouped under each
chosen state with a "Whole state" or "Only picked districts" badge.
In the New campaign wizard it starts from the campaign's target states (`targetRegions`, step "Audience"; names that are
not Indian states, such as district names an agent saved there, are skipped) until someone changes it by hand. Before
this, those states were stored on NADIA's campaign only and never reached Meta, and an ad with no district picked ran
anywhere in India.

**How states and districts combine.** Meta ORs the entries of `targeting.geo_locations` (a person matching any entry is
reached), so sending a state and a district inside it would still reach the whole state. NADIA therefore:

* sends a chosen state with **no** picked district or village PIN **whole**, as `geo_locations.regions`;
* **narrows** a chosen state that has picked districts (or village PINs) to them: only their map anchors
  (`custom_locations`), PINs (`zips`) or district look-ups (`cities`) are sent, not the state;
* offers only districts inside the chosen states (filtered on each district option's `state`), and removes with a note
  any district or village outside them (an old draft or an API caller); a district whose state is unknown is kept and
  added on top;
* sends `countries: ["IN"]` only when no state, district or village is chosen (as before).

The picker says this in plain words, and the targeting preview, the wizard's review step, the draft page and the payload
(`review.states`: `chosen`, `whole_states`, `narrowed_to_districts`) show which states go whole and which are narrowed.
States are stored in the draft's existing `targeting` JSON (`states`, `region_states`, `narrowed_states`): no migration.

**Region keys and failing closed.** Meta needs each region's numeric `key`. At publish, before anything is created,
`MetaStudioClient.search_region` calls the targeting search `GET /search?type=adgeolocation&location_types=["region"]&country_code=IN&q=<state>`
and accepts only a row of type `region` in India whose name is the state's official name or a known alias (for example
Orissa → Odisha): never the first fuzzy hit or a same-named region of another country. If any state is not found the
publish is refused ("Could not find these states on Meta: …. Nothing was published.") and the state is never dropped. An
unknown state name is refused when the draft is saved (`422`).

**Special ad categories.** Regions are allowed for restricted categories (they are neither a sub-city location type nor a
radius); every existing restriction (age, gender, PINs, sub-city types, exclusions, radius, detailed targeting) still
applies. **Adding ads to an existing campaign** is unchanged: it reuses the ad set's own targeting.

Meta docs relied on: basic targeting, locations (`regions` by `key`)
<https://developers.facebook.com/docs/marketing-api/audiences/reference/basic-targeting#location>; targeting search
(`type=adgeolocation`, `location_types`, `country_code`)
<https://developers.facebook.com/docs/marketing-api/audiences/reference/targeting-search>; special ad categories
<https://developers.facebook.com/docs/marketing-api/audiences/special-ad-category/>. **Not verified against live Meta:**
the region search parameters and response fields (`key`, `name`, `type`, `country_code`), Meta's spelling of each state
(notably "Dadra and Nagar Haveli and Daman and Diu" and Ladakh, which may make those states unresolvable and so block a
publish), and that regions are accepted with a declared special ad category in India. Tests use a mocked Meta only.

## Ad link tags (Facebook or Instagram)

Every Ad Studio website ad (ad 1 and ads 2–4) sends `url_tags`
`utm_source=fb&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}&utm_term={{site_source_name}}&placement={{placement}}`
(`URL_TAGS`, `app/services/ads/studio/rules.py`). Meta fills the macros per click (URL dynamic parameters,
<https://www.facebook.com/business/help/2360940870872492>): `utm_term` becomes the site source (`fb`, `ig`, `msg`, `an`)
and `placement` the placement name, so `app/services/ads/platform_split.py` can count a sign-up as Facebook or Instagram
(it reads `utm_term` first, then `placement`; the Kiosk form keeps `placement` but may drop `utm_term`, so both are sent).
`utm_source=fb` is fixed text and says nothing about the platform. Meta appends the tags to the ad's link, and the link's
own query stays (for example `https://kiosk.eko.in/signup?bank=esaf` keeps `bank=esaf`, so the Kiosk page opens with ESAF
chosen). Lead-form ads have no website click and send no tags. Adding ads to an existing ad set uses the same tags. Not
verified against live Meta: that both macros are filled on every placement.

## Video and carousel ads

Each ad of a draft (ad 1 and ads 2–4, also when adding ads to an existing ad set) has a **format**: single image (the original ad), **single video** with a thumbnail, or **carousel** (2–10 cards, each with a picture, headline, optional description and link, and on Facebook-only ads an optional video). The format and cards live in the ad's copy (`copy.format`, `copy.cards`, `multi_share_optimized`, `end_card`; `extra_ads[i]` for ads 2–4). Rules: `app/services/ads/studio/formats.py`. Banned-word and wording checks run on every card's headline and description.

**API** (all `write` unless noted; a demonstration workspace keeps the files in the browser only):

- `PUT /api/v1/ads/studio/drafts/{id}/format` — `{position, format, cards?, multiShareOptimized?, endCard?}`. Files of removed cards are deleted.
- `PUT /drafts/{id}/media/{position}/{slot}/image` — a thumbnail (`thumbnail`) or card picture (`card-<key>`), raw body, JPEG / PNG / WebP up to 8 MB.
- `POST /drafts/{id}/media/{position}/{slot}/video` `{contentType, size}` → a media row with `chunkBytes`; then `PUT /drafts/{id}/media/{media_id}/chunk?seq=N` for each part in order, and `POST /drafts/{id}/media/{media_id}/complete` (checks the MP4/MOV header, size and duration). Slots `video` and `card-<key>-video`.
- `GET|DELETE /drafts/{id}/media/{media_id}` — the file (Range requests, at most one 8 MB part per response) / remove it.
- `POST /drafts/{id}/meta-preview?position=N` — **Preview on Meta** (`ads:manage`; see below).
- The draft reports `media`, `mediaMissing` (what each ad still needs) and `canPreviewOnMeta`; publish is refused with `studio.media_missing` (422) until nothing is missing.

**Storage.** There is no object store and the containers are read-only, so the files go in Postgres in ~8 MB parts: `ads_studio_media` (one row per file) and `ads_studio_media_chunks` (its bytes), migration `d4f6b8c0e2a5`. Both cascade with the draft and the workspace (privacy class `advertising_journal`). Limits: 100 MB per video (`media.MAX_VIDEO_BYTES`), 300 MB per draft. No new environment variable. nginx allows 9 MB request bodies only on the studio upload paths.

**Publish.** Before any Meta object is created, NADIA uploads every file the video and carousel ads need (pictures to `/act_X/adimages`; videos to `/act_X/advideos`, in one request up to 8 MB and with the resumable `start` / `transfer` / `finish` phases above that), waits until each video is ready (`status.video_status`, up to 90 s), then creates the creatives: video ads with `object_story_spec.video_data` (`video_id`, thumbnail `image_hash`, `title`, `message`, `link_description`, `call_to_action`), carousels with `link_data.child_attachments` (`multi_share_optimized`, `multi_share_end_card`). A failed or still-processing upload stops before anything is created (`not_sent`); press Publish again later and the uploaded ids are reused. What was uploaded is cached on the draft per ad account (`result.meta_media`, keyed by checksum) so a file is never sent twice. A card video is refused for ads that run on Instagram (Meta: not supported).

**Preview on Meta.** Uploads the ad's media to the ad account (write-policy action **`upload_media`**, target NADIA; read-only mode, demo workspaces, the credential and member checks apply) and calls `GET /act_X/generatepreviews` with the creative spec for the six placements (Facebook / Instagram × Feed, Stories, Reels) of the draft's platforms. Only iframe links that pass the same `safe_src` rules as the published-ad preview are returned (sandboxed, no referrer). The upload is reused at publish. Audited as "Ad Studio: previewed on Meta" (or "… failed"). Meta's preview links expire after 24 hours. A lead-form ad is previewed with a website-link button instead of the form (a preview cannot reference the form before publish).

**In the app.** New campaign step 4 "Media" and the draft's Media card: big format cards, drag-and-drop with progress, a thumbnail uploaded or taken from a frame of the video, a reorderable carousel editor, and phone-frame mock-ups of every placement ("See it everywhere", always labelled *Not a Meta preview*), plus the Preview on Meta button.

Limits and docs (read 2026-12-31): video creative https://developers.facebook.com/docs/marketing-api/reference/ad-creative-video-data/; carousel (2–5 cards, up to 10 with `multi_share_optimized`) https://developers.facebook.com/docs/marketing-api/reference/ad-creative-link-data/; card fields (`video_id` not supported on Instagram) https://developers.facebook.com/docs/marketing-api/reference/ad-creative-link-data-child-attachment/; video upload https://developers.facebook.com/docs/marketing-api/reference/ad-account/advideos/; previews https://developers.facebook.com/docs/marketing-api/reference/ad-account/generatepreviews/; video files (MP4/MOV, 1 s – 241 min, 4 GB) https://www.facebook.com/business/ads-guide/update/video. Instagram shows only the first 5 cards.

**Not verified live:** the `status.video_status` field and its values; whether video uploads must go to the `graph-video.facebook.com` host (NADIA uses the normal Graph host); the resumable upload on a real account; lead-form `call_to_action` on video ads and carousel cards; generatepreviews for Stories / Reels with video and carousel specs; the website-link stand-in for lead-form previews; whether Meta's preview iframe renders inside the sandbox flags.

## Not verified live

Nothing in this unit was verified against the real Marketing API, and no real ad, budget or status was changed. (One read request with a synthetic test token reached `graph.facebook.com` from a test during development and was refused by Meta; the cause was fixed and the test suite now blocks every non-loopback connection: see the Unit 5 report.) To verify on a Meta test app and test ad account (staging): the `filtering` syntax on `/act_X/campaigns` and `/act_X/adcreatives`; status read-back fields; the ad-account health fields and `spend_cap` units; the compatibility table; `special_ad_categories: ["NONE"]`, `special_ad_category_country` and the restriction errors; the classification of timeouts after a write.

## Rolling back

A schema downgrade below `b5d2f8a4c6e1` changes nothing on Meta, but the older release has none of these safeguards. Freeze advertising writes first and keep them frozen until a Unit 5 (or later) release is back: see `docs/OPERATIONS.md`, "Rolling back past the advertising safety migration".
