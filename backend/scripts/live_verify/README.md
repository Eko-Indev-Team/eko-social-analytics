# ADS-L1 staging verifier

From `backend`, run `python -m scripts.live_verify --output <private-directory>` for an offline evidence pair. It generates a fresh run ID, JSON and Markdown. No application settings, external network, credentials or database are needed. The local report exercises signed-request verification, ambiguous ad writes, the objective matrix, special-category rules and grant response classification. All provider checks start as `not_run`.

## Evidence and scope

* `locally_validated` means NADIA logic ran locally. `mocked` means a synthetic response or transport. `documented` records contract research only.
* Only a successful live response for the expected asset can produce `live_verified`. Missing, inconsistent or empty results stay inconclusive. One matching ad set does not validate the full matrix. Repeat with each approved objective and optimization pair.
* Filtering needs a pre-existing paused test object named with a previous run marker. Both campaigns and creatives must match the reference. An empty result proves nothing.
* Compare the spend cap with an independently recorded minor-unit value. An absent cap or a disabled account cannot authorize validation. India opt-in is compared only when an expected category is supplied.
* Optionally supply `grant_event` and `ad_operation` journal IDs. The verifier checks the workspace, subject or ad account before recording sanitized local evidence. These observations alone never count as live verification.
* Observe signed callbacks and grant outcomes through the application's journal. Never generate a real timeout, force a callback, or revoke a grant through this CLI. No automated mutation is provided for undocumented contracts. An empty permission list cannot establish prior DELETE success.
* Keep the output directory private. Reports include test asset IDs, allow-listed checks and a cleanup manifest. They exclude raw provider responses, authorization headers, names and tokens.

## Future staging authorization

No live execution has been approved for Unit 6. A future operator needs written authorization, a dedicated staging database, a sandbox test app, approved test assets and a protected expiring allow-list outside Git. Never load production settings. The legacy server token is not used. The operator must be authorized for the selected workspace. The CLI verifies the listed member's active account and advertising permissions against that workspace. The allow-list is an operator trust boundary and must be provisioned by an approver.

Use a JSON object keyed by numeric account ID without the act_ prefix. This intentionally expired example contains no secrets.

```json
{
  "22": {
    "workspace": "staging-workspace",
    "member": "approved-member",
    "app": "11",
    "account": "22",
    "page": "33",
    "subject": "44",
    "instagram": "55",
    "business": "66",
    "campaign": "77",
    "flow": "business",
    "sandbox": true,
    "expires": 0,
    "operations": ["read"],
    "scopes": ["pages_show_list", "ads_read"],
    "expected_cap_minor": 200,
    "categories": [],
    "expected_status": "PAUSED",
    "reference": "0123456789abcdef"
  }
}
```

For Unified Login use `flow=unified` and set `connection` to the workspace Instagram connection ID. Use `india_category` only when its value has been independently established.

Future staging reads require the separately provisioned `LIVE_VERIFY_APPROVED_MEMBER` and `LIVE_VERIFY_APPROVED_WORKSPACE` to match the allow-list. The live entry point requires `LIVE_VERIFY_AUTHORIZATION=approved-staging`, `LIVE_VERIFY_AD_ACCOUNT`, `--live`, `--workspace`, `--allow-list`, `--output` and interactive confirmation of the account and operation. Reads use the Unit 5 read-only Studio client. No ad is activated or budget set.

**Real mutation is disabled in Unit 6.** The CLI refuses every live mutation even if flags and credentials are present. The validator accepts only an injected MockTransport because the proposed sandbox proof field and validation-only contract lack positive verification. No report, member ID, account label or environment flag can enable a real write. The following describes the simulated contract and requirements for a separately reviewed future change.

The only optional mutation path is `--operation validate_paused_campaign`. It additionally requires `--allow-mutations`, explicit operation allow-listing, Business credentials with management permission, an exact test account match, positive provider sandbox proof and the Unit 5 eligibility checks. It sends a single PAUSED validate-only request. If the sandbox field is unavailable or undocumented for the configured version the gate stays closed. Never bypass this guard. Before any future approval confirm the proof field and validate-only support for that version. An unexpected returned object ID goes in the cleanup manifest. An interrupted run requires manual review by the run marker in Ads Manager before another attempt.

## Disconnect operations

Keep `META_GRANT_REVOCATION_ENABLED=false` until staging verification and approval. The flag alone cannot enable a real grant removal. The adapter requires test mode and a mock transport. A human note after an unknown response preserves the unknown state, blocks OAuth and prevents rollback. Provider processing can outlive the local request. There is no time-based release. Only separately reviewed provider completion evidence can justify a future release procedure. The timeout default is 20 seconds. Migrate all databases to `c6e301ae482d` before starting new processes. Stop older workers and callbacks before enabling the feature. Do not downgrade with open removals. Downgrade holds nonempty history in `_held_credential_revocations`. Freeze workspace and membership changes during rollback so the foreign keys can be restored.

Preview through `GET /api/v1/revocations/preview/{kind}/{id}`. Business previews use the session workspace. A provider request requires the preview generation and explicit revoke flag on the Facebook Page DELETE. Acknowledge advertising risk separately when indicated. Review history at `GET /api/v1/revocations`. The check endpoint only reads permissions. A human attestation is recorded separately from provider evidence. An ambiguous request cannot be replayed. Use Accounts to record manual removal only after confirming the original authorization and checking that removal is complete.
