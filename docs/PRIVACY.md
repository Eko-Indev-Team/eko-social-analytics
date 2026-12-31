# Privacy: data deletion, retention and legal holds (P0-5, P0-6)

Status: **engineering mechanism only; destructive behaviour switched off.** Built in Unit 8 (`feat/privacy-retention-infra`).
No retention period, legal basis or public legal wording has been approved by Eko yet (decision **D-1**). This document
describes what the code does and what it deliberately does not do. It is not a legal assessment, and passing tests are
not evidence of legal compliance.

Code: `backend/app/services/privacy/` (`classes.py` registry, `policies.py` policies and holds, `retention.py` previews and
purges, `deletion.py` receipts, `reapply.py` re-application), the two signed callbacks
(`services/facebook/signed.py`, `services/instagram/connections.py`), routes in `api/routes/privacy.py`, migration
`d7a4f2c9e1b3`. The Settings → Privacy tab is in `frontend/src/features/settings/PrivacyTab.tsx` (API mode only; the demo build shows no privacy data). Tests: `backend/tests/test_privacy.py`, `frontend/src/test/privacy.test.tsx`, `frontend/src/test/privacy-demo.test.tsx`, `frontend/e2e/specs/api/privacy.e2e.ts`.

## 1. What is decided and what is not

| Decided by the code (engineering) | Waiting for Eko (not decided here) |
|---|---|
| A fixed registry of data classes; nothing else can be targeted | Every retention period (D-1). `RETENTION_FLOORS` are all `None` |
| An absent policy means `retain`; `retain_days` NULL means no time-based purge; 0 is rejected | Which classes a person's deletion request covers beyond today's boundary |
| Mandatory removal of credentials, provider identifiers, profile data and identity-linked webhook payloads on a valid Meta request (R1.2-7 §7) | Whether Facebook Page content (posts, comments) is the deleting person's Platform Data (the `platform_content` / `audience_content` policy for Facebook defaults to retain) |
| Purges need `PRIVACY_PURGE_ENABLED=true` **and** an Owner-approved policy with a period | Turning purges on, per environment and per workspace |
| Legal holds can be placed by an Owner; releasing is switched off (`PRIVACY_HOLD_RELEASE_ENABLED=false`) | Who may place and release holds; which matters need one |
| Receipts state counts and reason codes only | The wording of the public status page and legal pages (REL-1 / P2-15) |
| Backups are not touched; a re-application command exists for restores | Backup retention period and erasure procedure (infrastructure owner) |
| Meta identity matching only on identifiers NADIA recorded from Meta | Whether the Business Integration signed callback carries the same `user_id` (X-11, live verification) |

## 2. Data classes

Defined in `classes.py`; every database table maps to exactly one class (`TABLE_CLASS`, enforced by a test, so a new
table fails until it is classified). Three kinds:

* **mandatory** — `provider_credentials`, `provider_identity_links`, `provider_profile`, `provider_webhook_payloads`.
  Removed for the matched identity on every valid deauthorization or data-deletion request. No policy row can exist for
  them and a legal hold does not block them (a token is never evidence).
* **configurable** — `platform_content`, `audience_content`, `lead_pii`, `messages`. Follow the workspace policy (absent ⇒ retain).
* **protected** — `advertising_journal`, `credential_evidence`, `audit_security`, `account_people`, `operational`,
  `business_records`, `agents_and_ai`, `publishing`, `deletion_receipts`, `privacy_controls`. Never deleted or anonymised
  by a privacy policy. No policy row can exist for them.

| Class | Actions | Purged by age | On a Meta deletion request |
|---|---|---|---|
| `platform_content` (Instagram media / insights, Facebook posts / Page insights) | retain, delete | no | Instagram: removed for the deleting account (existing behaviour; only a legal hold keeps it). Facebook: the matched Pages' content follows the policy |
| `audience_content` (Instagram, Facebook and workspace comments, their AI classifications) | retain, delete | yes | as `platform_content`; deleting a post or media cascades to its comments, so content whose comments are kept stays too (reason `dependency`) |
| `lead_pii` (Meta leads, website sign-ups, workspace leads, lead AI summaries) | retain, delete, anonymise | yes | not covered: submitted by prospects, not by the person who connected Meta (`not_linked_to_identity`) |
| `messages` (Messenger / Instagram Direct conversations, messages, attachment types; P1-1) | retain, delete | yes | not covered: written by customers, not by the person who connected Meta (`not_linked_to_identity`); deleting a conversation deletes its messages |

Anonymise replaces exactly the columns listed as PII for the table (`Target.pii`) and keeps qualification, attribution
and timestamps; a test checks that every column of every purge target is classified as PII or kept.

## 3. Cutoff semantics

* Cutoff = `now − retain_days` (UTC, `timestamptz`). A row is eligible only when its timestamp is **strictly older**
  than the cutoff; a row exactly at the cutoff is kept; a row whose timestamp is unknown (NULL) is never eligible.
* Timestamps used: Meta leads and website sign-ups — `created_at` (when NADIA stored them; Meta's own `created_time` is
  stored as text and is not used for a destructive decision); workspace leads — `created_at`; Instagram comments —
  `commented_at`, else `first_seen_at`; Facebook comments — `created_time`, else `created_at`; workspace comments —
  `received_at`, else `created_at`.
* Demonstration rows (`is_demo`) are never eligible, and demo workspaces are never purged.

## 4. Policy precedence (strongest first)

1. Mandatory deletion classes — always removed for a matched deletion request.
2. Protected classes and protected records (unresolved advertising operations, open or unknown revocations, receipts,
   audit evidence) — never removed by a policy.
3. Active legal holds — block every purge and the configurable part of a deletion request in their scope.
4. The workspace's approved policy for a configurable class.
5. No policy — `retain`.

A workspace policy can never override 1 or 2. Policy inputs are a class name from the registry, an action from that
class's list, and an integer number of days (strict: `"30"`, `30.5` and `true` are rejected); no table, column or SQL
comes from a request.

**Change control.** Only the Owner can change a policy (`admins:manage`). A change that is more destructive (retain →
anonymise → delete, or a shorter period) needs the class name typed as confirmation and an approval reference; a gentler
change takes effect at once. Every change writes an audit event with the previous and new value. An optional
`expectedVersion` refuses a change made on a stale page. Policy changes, hold placement and purges of one class
serialize on a per-workspace, per-class advisory lock.

## 5. Signed data-deletion lifecycle

### 5.1 Flows and identities

| Flow | Callback | Secret | Identities NADIA matches |
|---|---|---|---|
| Facebook legacy login (Page token through a person) | `/integrations/facebook/data-deletion` | `FACEBOOK_APP_SECRET` | `facebook_pages.provider_user_id` (app-scoped user id of the person whose login produced the Page token) |
| Facebook Login for Business | same | same | `facebook_business_connections.provider_user_id` (debug_token `user_id`); **X-11: not verified that the signed callback carries this id** |
| Instagram API with Instagram Login (legacy Instagram login) | `/integrations/instagram/data-deletion` | `INSTAGRAM_APP_SECRET` | `instagram_connections.app_scoped_user_id`, `ig_user_id` |
| Instagram through unified (Facebook) login | same | same | `instagram_connections.provider_user_id` (debug_token user) |

Identities are never treated as interchangeable between the two apps: each callback verifies with its own app secret,
matches only its own tables, and each status route returns only its own provider's receipts. A portfolio
(`client_business_id`), Page id, name or e-mail is never used to match.

### 5.2 Processing

1. Verify the `signed_request` exactly as before (HMAC-SHA256 with the provider's app secret, constant-time compare,
   `algorithm` must be `HMAC-SHA256`, a `user_id` is required, at most 8,192 characters). Any failure → 400, no receipt.
2. Take the grant advisory lock for the identity (serializes with connect, disconnect, revocation and sync).
3. **Replay:** a receipt with the same request digest (SHA-256 of the signed payload) is returned unchanged; nothing new
   is deleted. A replayed request therefore never erases a later reconnection.
4. **Issued-at fence:** connections made after the request's `issued_at` (plus five minutes of clock skew) are a new
   grant and are never removed by that request.
5. No match → a `pending` receipt (or the person's latest receipt, so a retry creates no duplicate). Nothing is guessed.
6. Match → for every affected workspace: mandatory classes removed; configurable classes decided per workspace (legal
   hold ⇒ kept; Instagram grant content ⇒ removed; Facebook content ⇒ the workspace policy, absent ⇒ kept).
7. The receipt is `completed` when nothing linked was retained, else `partially_retained` with reason codes.

A privacy deletion never calls Meta, never pauses, resumes, activates or changes an advertisement, and never touches
`ads_operations` or `credential_revocations`.

### 5.3 States

| Requested lifecycle state | Receipt `state` / how it appears |
|---|---|
| Received | transient inside the callback transaction (synchronous; a crash rolls everything back and Meta retries) |
| Identity unresolved | `pending` |
| Awaiting authorized processing | not used: the callback is processed at once; pending receipts are re-evaluated hourly |
| Processing | transient (same transaction) |
| Completed | `completed` |
| Partially completed / protected data retained | `partially_retained` (public `status`: `partially_completed`) |
| Blocked by policy or legal hold | `partially_retained` with reasons `policy` / `legal_hold`; mandatory classes are still removed |
| Failed / requires investigation | `failed` (a pending receipt whose re-application raised) |

Receipts written before Unit 8 have no `state`: `completed_at` set reads as `completed`, otherwise `pending`.

### 5.4 Pending receipts and later matches

`reapply.run` (hourly worker task) hashes the identity columns NADIA holds and compares them with pending receipts. A
pending receipt is applied only to connections that **already existed when the request arrived** (connection time unknown
or not after `requested_at`), for example an identity back-filled after the request. A grant given after a deletion
request is a new grant and is not erased; such a receipt stays `pending`. (The proposal said "applied when the same
identity is later recorded"; this is the narrower, safer reading — see the Unit 8 report, conflicts.)

### 5.5 Multiple workspaces

Meta names no workspace. When one identity matches in several workspaces, the defined rule is: mandatory classes are
removed in every workspace where the identity matches; each workspace's own policy and holds govern its configurable
rows. The receipt totals the counts; per-workspace detail is stored internally (`workspace_outcomes`) and each
workspace's administrators see only their own part in Settings → Privacy. No workspace name or id is ever returned
publicly.

## 6. Previews and purges

* **Preview** (`GET /privacy/retention/preview`, Owner and Admin): per class — policy, status (`retain`, `no_period`,
  `held`, `ready`, `nothing_due`, `demo_excluded`), cutoff, eligible and held counts, oldest and newest dates per table,
  the per-run limit and a digest of the exact row set; plus counts of protected records (unresolved advertising
  operations, open or unknown revocations). It reads only: no write, no audit row, no provider call, no record content.
  A preview is not a guarantee.
* **Run** (`POST /privacy/retention/run`, Owner only): needs the global switch, the class name typed, the preview's digest
  and cutoff. Inside one transaction it takes the class lock (a concurrent run is refused at once), locks the policy row,
  re-checks the live workspace and holds, re-plans with the same code and refuses (`plan_changed`) if the digest differs.
  Above the per-run limit (`PRIVACY_PURGE_MAX_ROWS`, default 1,000 per class) nothing is deleted and Owners are
  notified (`privacy.purge_cap_exceeded`). Otherwise exactly the planned rows are deleted or anonymised in batches of
  200, and one audit event records the counts. Any error rolls the whole run back.
  Rows written from a planned row's personal data are part of the plan and go with it for both actions: a workspace
  lead's AI summaries (`lead_ai_summaries`) are listed in the preview, covered by the digest and deleted explicitly
  (not left to the database cascade), so anonymising a lead never leaves its summary behind. An anonymised workspace
  lead's handle becomes `anon-` + 24 hex characters of md5(lead id), because handles are unique per workspace.
* **Schedule:** the hourly `nadia.privacy.maintain` task re-applies pending receipts and, only when
  `PRIVACY_PURGE_ENABLED=true`, runs the same executor for every live workspace with an approved period. Overlap is
  prevented by the per-class lock; each workspace runs in its own transaction; failures are logged with the exception
  class only.

There is no generic delete endpoint and no table selection by request.

## 7. Legal holds

`legal_holds`: workspace, scope (one configurable class, or all), reason category (`litigation`, `regulatory`,
`investigation`, `customer_dispute`, `other`), internal note, who placed it and when; release fields. Placing a hold is
Owner-only, audited, and waits for any running purge of the affected classes. **Releasing is switched off** until Eko
decides who may release holds; when enabled it is Owner-only and needs `RELEASE HOLD` typed and a reason. Hold reasons
and notes never appear on a public receipt (only the code `legal_hold`). A hold does not stop the mandatory removal of
credentials and identifiers. The database downgrade refuses while a hold is active.

## 8. Receipts

`GET /integrations/{facebook|instagram}/data-deletion/{code}` (public). The code is 24 random hex characters. The
response has the state, completion time, the interim factual sentence used before Unit 8, per-class counts with reason
codes, and the statement that copies in backups and data held by Meta are not covered. It never contains the provider
user id, a workspace id or name, Page names, hold reasons or record content. An unknown code always gives the same 404.
The callback response (`url`, `confirmation_code`) is unchanged.

## 9. Backups, caches, logs and other copies

| Location | Controlled by NADIA | What a deletion or purge does |
|---|---|---|
| PostgreSQL rows | yes | deleted, anonymised or cleared as above |
| `pg_dump` backups (`deploy/backup.sh`) | no (infrastructure owner) | **untouched**; older copies remain until the backups expire |
| Restored backup | partly | can resurrect deleted rows and revoked credentials: follow the restore rule below |
| Redis (Celery broker, results) | yes | holds job ids only; tasks re-read rows, so a deleted row is simply not found |
| Queued jobs | yes | Instagram jobs of a deleted connection are cancelled; Facebook Page syncs are retired; workers are fenced by the credential generation |
| AI caches (`ai_analysis_cache`, `ai_response_cache`) | yes | expire by housekeeping; not tied to an identity |
| Application logs | yes (format), no (retention) | access logs redact `signed_request`, `code`, `state` and tokens; signed requests, secrets and tokens are never logged; log retention belongs to the host |
| Excel exports and downloads | no | files already downloaded by staff are outside NADIA |
| Temporary files | yes | none are written by these features |
| Stored media (`instagram_publish_assets`, `facebook_video_assets`) | yes | business content; retained (video bytes are emptied once Facebook accepted the video) |
| External AI providers | no | NADIA sends no customer data unless `AI_CUSTOMER_DATA_APPROVED`; nothing in Unit 8 calls an AI provider |
| Meta's own systems | no | NADIA cannot delete Meta's copies; receipts say so |

**Restore rule.** Before restoring a backup over a live database: export `instagram_data_deletion_requests` from the
current database (it holds hashes, counts and codes only). After the restore, re-insert receipts missing from the
backup, then run, before the application is reopened:

    python -m app.services.privacy.reapply --include-completed

This re-applies completed receipts to connections that existed when each request arrived (counts only are printed).
Then check `GET /privacy` for each affected workspace. The procedure is a proposal for the infrastructure owner; Unit 8
did not access or change any real backup.

## 10. Migration and rollback

`d7a4f2c9e1b3` (after `c6e301ae482d`) adds `data_retention_policies`, `legal_holds` and five nullable receipt columns.
It is additive: no data is rewritten, nothing is enabled, no purge runs.

Downgrade:

* **refuses while any legal hold is active** (the older code cannot honour a hold). A refused downgrade changes nothing.
  Recovery: export the active holds (`SELECT * FROM legal_holds WHERE released_at IS NULL`) to the approved evidence store,
  have the hold owner confirm in writing that the application may run without enforcing them during the rollback window,
  release them in the application (once release is enabled) or record the decision, then downgrade;
* with nothing to keep (no policy, no hold, no receipt carrying a Unit 8 value) simply drops what the upgrade added;
* otherwise keeps policies and hold history in `_held_data_retention_policies` and `_held_legal_holds` and the receipts'
  Unit 8 columns in `_held_receipt_extensions`, with their foreign keys kept; re-upgrading restores all three. While
  anything is held, a further downgrade that would drop workspaces, team members or receipts (for example to `base`)
  fails with PostgreSQL's "other objects depend on it" error and rolls back completely: the held rows must be exported
  and removed deliberately first. Deleting a workspace under the older code removes its held rows with it, as at head;
* there is no override flag;
* neither direction restores revoked credentials or deleted rows.

While downgraded no policy is applied (the older code has no purge) and the deletion callbacks fall back to their older,
narrower behaviour.

## 11. Configuration (safe defaults)

| Variable | Default | Meaning |
|---|---|---|
| `PRIVACY_PURGE_ENABLED` | `false` | global switch for purges (schedule and API); previews always work |
| `PRIVACY_PURGE_MAX_ROWS` | `1000` (1–10,000) | per workspace and class; a larger plan is not run and Owners are notified |
| `PRIVACY_HOLD_RELEASE_ENABLED` | `false` | releasing legal holds from the application |

## 12. Cascade review

* Workspace deletion would cascade to every workspace-owned table, including `ads_operations`, `credential_revocations`,
  receipts' workspace links and holds. **No application path deletes a workspace**; this must stay an operator action
  with the advertising freeze in docs/OPERATIONS.md.
* Ad Studio drafts can be deleted only before they go live; a published draft is kept as a record. `ads_operations.draft_id`
  is `SET NULL`, so even a deleted draft never removes an operation.
* Member removal sets actor references to NULL (`ads_operations`, `credential_revocations`, policies, holds) and keeps the
  recorded actor text in the evidence.
* Privacy purges delete leaf rows only: comments (no children; classifications removed explicitly), leads (their AI
  summary cascades — same class; `comments.lead_id` is set NULL), Meta leads and sign-ups (no children). Facebook posts and
  Instagram media are deleted only when their comments may be deleted too.
* The Instagram deletion keeps the connection row as a tombstone (credential generation preserved for fencing); the
  Facebook deletion keeps Page and business rows with their generation counters and selected Page / ad account ids.

## 13. Non-database storage

See §9. The demo build stores nothing server-side. The Playwright harness uses disposable PostgreSQL containers labelled
`nadia.e2e` and never runs against a real database.

## 14. Table inventory

Generated from the models and the registry (87 tables after migration `b8d2f4a6c0e1`: 84 before the privacy migration, plus
`data_retention_policies` and `legal_holds`). "Workspace (cascade)" means the row is deleted with its workspace.

| Table | Class | Workspace-owned | Personal data | Provider identity | Sensitivity | Foreign keys (on delete) | Existing deletion | Existing retention | Unit 8 strategy | Protected evidence |
|---|---|---|---|---|---|---|---|---|---|---|
| `account_daily_metrics` | business_records | no (global) | none expected | — | low | account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `account_kpis` | business_records | no (global) | none expected | — | low | account_id→account_reporting_periods (cascade); period_start→account_reporting_periods (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `account_reporting_periods` | business_records | no (global) | none expected | — | low | account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `account_telemetry` | business_records | no (global) | none expected | — | low | account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `activity_actors` | audit_security | no (global) | staff display names | — | low | — | none (kept until workspace deletion) | indefinite | never purged by policy; sessions keep their fixed window | — |
| `activity_events` | audit_security | yes | actor, IP, user agent, summaries | — | high | workspace (cascade); account_id→instagram_accounts (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; sessions keep their fixed window | audit evidence |
| `ads_creative_images` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_creative_labels` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_creatives` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_leads` | lead_pii | yes | name, phone, pincode, answers, staff notes (Unit 9) | Meta lead id; follow-up status, assigned member and Meta campaign / ad set ids are kept on anonymise | high | workspace (cascade) | never ("leads are never deleted") | indefinite | delete or anonymise by age policy; not covered by a Meta deletion request | — |
| `ads_meta_ads` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_operations` | advertising_journal | yes | actor member; request summary | ad account, Meta object ids | medium | workspace (cascade); draft_id→ads_studio_drafts (set null); initiated_by_member_id→team_members (set null); resolved_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; unresolved operations are protected | unknown / reconciliation_required operations |
| `ads_optimization` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_reference_datasets` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_entities` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_insights_daily` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_data_sync_states` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_spending_policies` | advertising_journal | yes | approver member | — | low | workspace (cascade); updated_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; unresolved operations are protected | — |
| `ads_studio_drafts` | advertising_journal | yes | ad copy; creator member | Meta object ids | low | workspace (cascade); campaign_id→campaigns (set null); created_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; unresolved operations are protected | drafts referenced by unresolved operations |
| `ads_studio_ad_images` | advertising_journal | yes | ad pictures of ads 2–4 of a draft | — | low | workspace (cascade); draft_id→ads_studio_drafts (cascade) | deleted with its draft | indefinite | never purged by policy; follows its draft | — |
| `ads_studio_media` | advertising_journal | yes | ad videos, video thumbnails and carousel card pictures of a draft (metadata: kind, size, length, checksum) | — | low | workspace (cascade); draft_id→ads_studio_drafts (cascade) | deleted with its draft | indefinite | never purged by policy; follows its draft | — |
| `ads_studio_media_chunks` | advertising_journal | yes | the bytes of those videos and pictures, in ~8 MB parts | — | low | workspace (cascade); media_id→ads_studio_media (cascade) | deleted with its media row | indefinite | never purged by policy; follows its draft | — |
| `ads_sync_runs` | advertising_journal | yes | — | — | low | workspace (cascade); triggered_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; unresolved operations are protected | — |
| `ads_targeting_records` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `ads_website_signups` | lead_pii | yes | name, mobile, shop address | — | high | workspace (cascade) | none (kept until workspace deletion) | indefinite | delete or anonymise by age policy; not covered by a Meta deletion request | — |
| `agent_actions` | agents_and_ai | yes | proposed message text may name a lead | — | medium | workspace (cascade); decided_by→team_members (set null); run_id→agent_runs (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `agent_eval_cases` | agents_and_ai | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `agent_eval_runs` | agents_and_ai | yes | none expected | — | low | workspace (cascade); triggered_by→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `agent_feedback` | agents_and_ai | yes | staff feedback text | — | low | workspace (cascade); action_id→agent_actions (cascade); member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `agent_knowledge` | agents_and_ai | yes | none expected (each agent's rules, templates, FAQ answers, playbooks, examples); staff note | — | low | workspace (cascade); action_id→agent_actions (set null); created_by→team_members (set null); approved_by→team_members (set null) | none (kept until workspace deletion; every change is a new version) | indefinite | retained; purge classification open | — |
| `agent_runs` | agents_and_ai | yes | derived text may mention leads | — | medium | workspace (cascade); requested_by→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `agents` | agents_and_ai | yes | none expected | — | low | workspace (cascade); updated_by→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `ai_analysis_cache` | operational | yes | none expected | — | low | workspace (cascade) | housekeeping | until expiry | existing fixed windows | — |
| `ai_jobs` | agents_and_ai | yes | job inputs (ids) | — | low | workspace (cascade); requested_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `ai_response_cache` | operational | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `ai_usage_records` | agents_and_ai | yes | none expected | — | low | workspace (cascade); job_id→ai_jobs (set null) | none (kept until workspace deletion) | indefinite | retained; purge classification open | — |
| `audience_breakdowns` | business_records | no (global) | none expected | — | low | account_id→audience_snapshots (cascade); period_start→audience_snapshots (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `audience_snapshots` | business_records | no (global) | none expected | — | low | account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `auth_sessions` | audit_security | yes | IP, user agent | — | high | workspace (cascade); user_id→users (cascade) | housekeeping | 7 days after expiry / revocation | never purged by policy; sessions keep their fixed window | — |
| `campaign_detail_extras` | business_records | no (global) | none expected | — | low | campaign_id→campaigns (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `campaign_lead_channels` | business_records | no (global) | none expected | — | low | campaign_id→campaigns (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `campaign_lead_funnel_stages` | business_records | no (global) | none expected | — | low | campaign_id→campaigns (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `campaign_metrics` | business_records | no (global) | none expected | — | low | campaign_id→campaigns (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `campaigns` | business_records | yes | none expected | — | low | workspace (cascade); account_id→instagram_accounts (restrict); studio_draft_id→ads_studio_drafts (set null) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `chat_questions` | operational | yes | a staff member's question to Chat with NADIA and its answer (may quote the workspace's data) | — | medium | workspace (cascade); member_id→team_members (set null) | answered / failed questions removed 48 hours after they were asked (chat bridge, KEEP_HOURS) | 48 hours | existing fixed window | — |
| `comment_classifications` | audience_content | yes | AI explanation of a comment | — | medium | workspace (cascade); job_id→ai_jobs (set null); reviewed_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | delete by policy (age or deletion request); classification goes with it | — |
| `comment_period_summaries` | business_records | yes | none expected | — | low | workspace (cascade); account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `comment_sentiment_daily` | business_records | yes | none expected | — | low | workspace (cascade); account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `comments` | audience_content | yes | author name, handle, location, text | handle | high | workspace (cascade); account_id→instagram_accounts (cascade); campaign_id→campaigns (set null); content_id→content_items (cascade); lead_id→leads (set null) | none (kept until workspace deletion) | indefinite | delete by policy (age or deletion request); classification goes with it | — |
| `content_analytics` | business_records | no (global) | none expected | — | low | content_id→content_items (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `content_items` | business_records | yes | none expected | — | low | workspace (cascade); account_id→instagram_accounts (restrict); campaign_id→campaigns (set null) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `conversations` | messages | yes | customer's page- / Instagram-scoped id, display name | participant id | high | workspace (cascade) | none (kept until workspace deletion) | indefinite | delete by age policy (cascades to its messages); not covered by a Meta deletion request | stored only when MESSAGING_ENABLED |
| `credential_health` | credential_evidence | yes | — | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | never purged by policy; open / unknown revocations protected | — |
| `credential_revocations` | credential_evidence | yes | subject id while open (then cleared); actor | grant_hash, subject | high | workspace (cascade); requested_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | never purged by policy; open / unknown revocations protected | pending / in_progress / unknown; evidence of confirmed ones |
| `data_retention_policies` | privacy_controls | yes | approver member, approval reference | — | low | workspace (cascade); approved_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; rollback keeps them in holding tables | — |
| `direct_messages` | messages | yes | message text; the other person's page- / Instagram-scoped id (`thread_id`) | thread id | high | workspace (cascade) | rows older than 30 days removed by the agents' runner (DM_KEEP_DAYS) | 30 days | delete by age policy; not covered by a Meta deletion request | stored only while the DM Responder agent is on and MESSAGING_ENABLED is off (with the inbox on, the agent uses the inbox copy: one copy per DM) |
| `facebook_business_connections` | provider_identity_links | yes | encrypted token; granted scopes | provider_user_id | critical | workspace (cascade) | token cleared on disconnect / deletion; row kept | row kept (tombstone) | clear ids + credentials on deletion; keep tombstone row | generation counter; selected Page / ad account ids (prevent server-token fallback) |
| `facebook_business_assets` | business_records | yes | none expected (`selected_by` is a member id) | Meta ad account id, Admin label | low | workspace; workspace_id→facebook_business_connections (cascade) | removed with the connection row; a reconnect to another business removes them | while the connection row exists | retained (no personal data) | P1-24; one workspace per ad account (unique) |
| `facebook_comments` | audience_content | yes | commenter name, message | — | high | workspace (cascade); page_id→facebook_pages (cascade); post_id→facebook_posts (cascade) | none (kept until workspace deletion) | indefinite | delete by policy (age or deletion request); classification goes with it | — |
| `facebook_page_daily` | platform_content | yes | aggregates | — | low | workspace (cascade); page_id→facebook_pages (cascade) | none (kept until workspace deletion) | indefinite | delete on deletion (Instagram: always; Facebook: policy); not purged by age | — |
| `facebook_pages` | provider_identity_links | yes | encrypted Page token; connecting member | provider_user_id | critical | workspace (cascade); connected_by_member_id→team_members (set null) | token cleared on disconnect / deauthorize / deletion; row kept | row kept (tombstone) | clear ids + credentials on deletion; keep tombstone row | generation counters and webhook state (fencing) |
| `facebook_posts` | platform_content | yes | Page post text; author member | post id | low | workspace (cascade); created_by_member_id→team_members (set null); page_id→facebook_pages (cascade) | none (kept until workspace deletion) | indefinite | delete on deletion (Instagram: always; Facebook: policy); not purged by age | — |
| `facebook_sync_jobs` | operational | yes | none expected | — | low | workspace (cascade); page_id→facebook_pages (cascade); triggered_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `insights` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `instagram_account_insights` | platform_content | yes | aggregates | — | low | workspace (cascade); connection_id→instagram_connections (cascade) | deleted on Instagram disconnect and deletion | until disconnect | delete on deletion (Instagram: always; Facebook: policy); not purged by age | — |
| `instagram_accounts` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `instagram_comments` | audience_content | yes | commenter username, text | commenter handle | high | workspace (cascade); connection_id→instagram_connections (cascade); media_id→instagram_media (cascade) | cascade with media | until disconnect | delete by policy (age or deletion request); classification goes with it | — |
| `instagram_mentions` | audience_content | yes | caption, comment text, permalink | — | high | workspace (cascade); connection_id→instagram_connections (cascade) | deleted on Instagram disconnect and deletion | until disconnect | delete by policy (age or deletion request) | — |
| `instagram_connections` | provider_identity_links | yes | username, name, picture URL, counts | ig_user_id, app_scoped_user_id, provider_user_id | high | workspace (cascade); connected_by_member_id→team_members (set null) | profile + ids cleared on deletion; row kept | row kept (tombstone) | clear ids + credentials on deletion; keep tombstone row | generation counters (fencing) |
| `instagram_data_deletion_requests` | deletion_receipts | no (global) | SHA-256 of the provider user id only | hash | low | — | none (kept until workspace deletion) | indefinite | retained (proof of handling) | all |
| `instagram_media` | platform_content | yes | business's own captions | media id | low | workspace (cascade); connection_id→instagram_connections (cascade) | deleted on Instagram disconnect and deletion | until disconnect | delete on deletion (Instagram: always; Facebook: policy); not purged by age | — |
| `instagram_media_insights` | platform_content | yes | aggregates | — | low | workspace (cascade); media_id→instagram_media (cascade) | cascade with media | until disconnect | delete on deletion (Instagram: always; Facebook: policy); not purged by age | — |
| `instagram_oauth_states` | operational | yes | state hash, user id | — | medium | workspace (cascade); member_id→team_members (cascade); session_id→auth_sessions (cascade); user_id→users (cascade) | housekeeping | 1 day after expiry / use | existing fixed windows | — |
| `post_series` | publishing | yes | post text; author member | — | low | workspace (cascade); created_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained | — |
| `post_series_items` | publishing | yes | a text changed for one date | — | low | workspace (cascade); series_id→post_series (cascade); facebook_post_id→facebook_posts (set null); instagram_publication_id→instagram_publications (set null) | deleted with its series | indefinite | retained | — |
| `post_first_comments` | publishing | yes | the website-link comment text; author member | comment id | low | workspace (cascade); facebook_post_id→facebook_posts (cascade); instagram_publication_id→instagram_publications (cascade); created_by_member_id→team_members (set null) | deleted with its post | indefinite | retained | — |
| `facebook_video_assets` | publishing | yes | uploaded videos (bytes emptied once Facebook accepted them and no pending date needs them) | — | low | workspace (cascade); created_by_member_id→team_members (set null) | bytes released after use; row kept | indefinite | retained | — |
| `instagram_publications` | publishing | yes | captions; author member | media id | low | workspace (cascade); connection_id→instagram_connections (cascade); created_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained | — |
| `instagram_publish_assets` | publishing | yes | uploaded images | — | low | workspace (cascade); created_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained | — |
| `instagram_sync_runs` | operational | yes | none expected | — | low | workspace (cascade); connection_id→instagram_connections (cascade); triggered_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `instagram_tokens` | provider_credentials | yes | encrypted access token | token subject | critical | workspace (cascade); connection_id→instagram_connections (cascade) | deleted on disconnect, deauthorize and deletion | until disconnect | delete on every valid deletion / deauthorization (mandatory) | — |
| `invitations` | account_people | yes | invitee e-mail | — | medium | workspace (cascade); invited_by_member_id→team_members (set null); member_id→team_members (cascade) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `lead_ai_summaries` | lead_pii | yes | AI summary of a lead | — | medium | workspace (cascade); job_id→ai_jobs (set null); lead_id→leads (cascade) | none (kept until workspace deletion) | indefinite | delete or anonymise by age policy; not covered by a Meta deletion request | — |
| `leads` | lead_pii | yes | name, handle, location, first message, notes | handle | high | workspace (cascade); campaign_id→campaigns (restrict); content_id→content_items (set null); source_comment_id→comments (set null) | none (kept until workspace deletion) | indefinite | delete or anonymise by age policy; not covered by a Meta deletion request | — |
| `legal_holds` | privacy_controls | yes | placing member; internal note | — | medium | workspace (cascade); placed_by_member_id→team_members (set null); released_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | retained; rollback keeps them in holding tables | all (history too) |
| `message_attachments` | messages | yes | — (attachment type only; Meta URLs are not stored) | — | low | workspace (cascade); message_id→messages (cascade) | cascade with message | indefinite | delete by age policy | — |
| `messages` | messages | yes | message text | — | high | workspace (cascade); conversation_id→conversations (cascade); sent_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | delete by age policy; not covered by a Meta deletion request | the webhook log never holds message text |
| `messaging_import_runs` | operational | yes | counts per account (internal account ids), error code; no message text | — | low | workspace (cascade); triggered_by_member_id→team_members (set null) | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `meta_webhook_events` | operational | yes | raw payload (may hold comment text, lead ids; a lead event waiting for its form (`lead_form_pending_check`, ADS-OAUTH-3) holds only leadgen, form, Page and ad ids, never answers) | account_id | high | workspace (cascade) | housekeeping; Instagram account payloads on deletion | META_WEBHOOK_RETENTION_DAYS (30) after finishing | existing fixed windows | — |
| `notification_deliveries` | account_people | yes | recipient e-mail address; for report e-mails, the attached files' names, sizes and SHA-256 (no file content is stored) | — | medium | workspace (cascade); notification_id→notifications (cascade) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `notification_preferences` | account_people | yes | member preferences | — | low | workspace (cascade); member_id→team_members (cascade) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `notifications` | account_people | yes | recipient; text names accounts only | — | low | workspace (cascade); recipient_member_id→team_members (cascade); report_id→reports (set null) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `password_reset_tokens` | account_people | no (global) | token hash | — | high | user_id→users (cascade) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `recommended_actions` | business_records | yes | none expected | — | low | workspace (cascade); insight_id→insights (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `reference_documents` | business_records | no (global) | none expected | — | low | — | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `report_campaigns` | business_records | no (global) | none expected | — | low | campaign_id→campaigns (cascade); report_id→reports (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `report_content_items` | business_records | no (global) | none expected | — | low | content_id→content_items (cascade); report_id→reports (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `reports` | business_records | yes | none expected | — | low | workspace (cascade); account_id→instagram_accounts (restrict; null for live reports) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `report_runs` | business_records | yes | staff display name of who asked for a run (`requested_by`; "Schedule" for scheduled runs) | — | low | workspace (cascade); report_id→reports (cascade) | with the report | indefinite | retained (aggregate figures, no personal data in them; `figures_sha256` makes them immutable once stored) | — |
| `sync_logs` | operational | yes | error text | — | low | workspace (cascade); account_id→instagram_accounts (cascade) | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `team_members` | account_people | yes | staff name, e-mail, role | — | medium | workspace (cascade); user_id→users (set null) | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `users` | account_people | no (global) | staff name, e-mail, password hash | Google sub (if used) | high | — | none (kept until workspace deletion) | indefinite | member removal workflow (not in Unit 8) | — |
| `worker_heartbeats` | operational | no (global) | none expected | — | low | — | none (kept until workspace deletion) | indefinite | existing fixed windows | — |
| `workspace_documents` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `workspace_settings` | business_records | yes | none expected | — | low | workspace (cascade) | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |
| `workspaces` | business_records | no (global) | none expected | — | low | — | none (kept until workspace deletion) | indefinite | retained (no personal data) | — |

## 15. Open decisions

* D-1 (Eko legal): every retention period, floors, which classes a deletion request covers, hold authority, receipt and legal-page wording (REL-1 / P2-15).
* Infrastructure owner: backup retention and erasure; adoption of the restore rule in §9.
* X-11: whether the Business Integration signed callback carries the recorded `user_id` (live verification).
* `agents_and_ai` and `account_people`: purge classification (member offboarding is not in Unit 8).
