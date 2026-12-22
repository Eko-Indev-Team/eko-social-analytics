# API routes without a NADIA screen

Every signed-in route has a caller in the web app, or it appears in the table below with the reason it has none
(AC-X-6). `backend/tests/test_api_callers.py` checks that each route listed here still exists, so a renamed or removed
route cannot leave a stale entry behind.

Batch 9 (X-6) wired three routes that had no caller:
- `POST /ai/jobs/{job_id}/cancel`: **Cancel** on every AI progress bar.
- `POST /agents/actions/{action_id}/copy`: **Copy text** on an agent proposal. It is sent only after the text has been copied.
- `GET /agents/eval`: the **Evaluation history** card on Agents → Metrics.

It also wired `POST /revocations/{rid}/retry`: **Send removal again**, with a confirmation step, on a failed or unsent
removal of Meta access.

## API-only routes

| Method | Path | Why there is no screen |
|---|---|---|
| GET | /auth/google/callback | Google's OAuth redirect target; the browser arrives here from Google, not from a button. |
| GET | /integrations/facebook/callback | Meta's OAuth redirect target for Facebook Login. |
| GET | /integrations/instagram/callback | Meta's OAuth redirect target for Instagram Login. |
| POST | /integrations/facebook/deauthorize | Called by Meta's servers when a person removes the app; signed request, no session. |
| POST | /integrations/instagram/deauthorize | Called by Meta's servers when a person removes the app; signed request, no session. |
| POST | /integrations/facebook/data-deletion | Meta's data-deletion callback; signed request, no session. |
| POST | /integrations/instagram/data-deletion | Meta's data-deletion callback; signed request, no session. |
| GET | /integrations/facebook/data-deletion/{code} | The status URL Meta shows the person after a deletion request. |
| GET | /integrations/instagram/data-deletion/{code} | The status URL Meta shows the person after a deletion request. |
| GET | /integrations/instagram/publish-assets/{asset_id} | Fetched by Meta while it publishes an Instagram post; NADIA's screens upload with `PUT /integrations/instagram/publish-assets`. |
| GET | /platform/workspaces | A platform-operator listing across workspaces; NADIA has no platform-operator screen, and workspace members must not see other workspaces. |
| POST | /privacy/holds/{hold_id}/release | Switched off until Eko decides who may release a legal hold (see docs/PRIVACY.md); a button would only show an error. |
| PATCH | /ads/studio/drafts/{draft_id}/business-campaign | Changes a live Meta campaign's name, budget or pause state. Its screen is deferred with the ads-screen items (M-16, M-18, M-20–29) until live Meta ads are verified. |
| GET | /settings/notification-triggers | Labels for the Settings → Notifications alert rules. The UI ships the same labels, and those rules are saved but not applied yet (P2-1 shows that notice); wire it when the alert rules start working (P2-2). |
