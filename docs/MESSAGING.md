# Messaging inbox and webhook operations (Batch 8: P1-1, P1-23)

NADIA shows Messenger and Instagram Direct conversations of a workspace in one inbox (`/messages`) and lets a person
reply. The Settings → Webhooks tab shows what Meta delivered to the workspace (P1-23). **Everything is off by default.**
Verified only with mocked Graph calls and synthetic data; nothing here has been tried against live Meta.

## Server flags (all default off)

| Flag | Effect when off |
| --- | --- |
| `MESSAGING_ENABLED` | Message webhook events are recorded (ids only) but not fetched; no send; the FB Page subscription does not add the `messages` field; the agent `send_instagram_dm` tool refuses with `messaging_disabled`. |
| `MESSAGING_HUMAN_AGENT_APPROVED` | No Messenger `HUMAN_AGENT` tag: replies only within 24 hours of the customer's last message. Turn on only after Meta grants the Human Agent permission. |
| `AI_CUSTOMER_DATA_APPROVED` (existing) | "Suggest a reply" is refused: customer messages are never sent to the AI provider. |

## What is stored

- `conversations`, `messages`, `message_attachments` — every row has `workspace_id` and is tenant-filtered.
- Message text is fetched from the Graph API (`GET /{mid}`) by the webhook worker; the webhook log (`meta_webhook_events`)
  keeps only ids and the processing result, never the text.
- Attachments: type and Meta's URL metadata only, no file download.
- Inbound messages are deduplicated by (workspace, platform, provider message id); a Meta retry is a no-op.
- Privacy class `messages` (configurable retention, see `docs/PRIVACY.md`). Not linked to Meta's deletion callback, like
  `lead_pii`: handled by workspace retention and erasure requests.

## Sending a reply — checks on the server, in order

1. Permission `messages:reply` (Owner, Admin, Editor). Viewer has no `messages:*` until D-4 is decided.
2. `MESSAGING_ENABLED` on → else 409 `messaging_disabled`.
3. Not the demonstration workspace → else 409 `demo_workspace`; not read-only integration mode → `integration_read_only`.
4. Reply window: the customer wrote within 24 hours → standard reply. Messenger only: within 7 days with
   `MESSAGING_HUMAN_AGENT_APPROVED` → `HUMAN_AGENT` tag. Else `outside_window`; no customer message → `no_customer_message`.
5. Credential usable: Page / account connected, messaging permission granted (`pages_messaging`;
   `instagram_business_manage_messages`), token readable and unexpired → else `credential_unusable` with the reason.
   Instagram accounts connected through Facebook Login (unified) are refused with `unsupported_setup`.
6. Idempotency key (client sends one per composed reply): the same key returns the first result and never sends twice;
   a key reused on another conversation is 422.
7. Result states: `sent` (Meta returned a mid), `failed` (Meta refused; code and message kept), `unknown` (timeout or
   network error after the request left: **not retried automatically**, because it may have been delivered). A later
   `message_echo` webhook may add a `page_echo` row for it.
8. Every attempt is written to the activity log (category Leads, kind "Message Reply"); text is not logged.

AI: "Suggest a reply" calls the AI gateway with data class `customer`, returns a draft into the composer only, flags
suspected prompt injection, and never sends. Sending a draft is a separate human click (`origin=ai_draft`). No automation
or agent sends an AI reply; the lead follow-up agent's Instagram DM still needs approval and now also an open window.

## Webhook operations (P1-23)

- `GET /webhooks/events` (`webhooks:read`, Owner/Admin): this workspace's events only, filters `source`, `field`,
  `status`, counts per status, retention days. Payloads are not returned.
- `GET /webhooks/status`: per Page / Instagram account whether messages are subscribed, and why a change is refused
  (`endpoint_not_configured`, `demo_workspace`, `integration_read_only`, `connection_unavailable`, `permission`,
  `instagram_login_dashboard`).
- Facebook Page subscription stays on the Facebook Page screen; Instagram (unified) subscribe / unsubscribe is on the tab.

## Before this can be used with real customers (not done; needs separate approval)

1. Meta App Review for `pages_messaging` and `instagram_business_manage_messages` (and Human Agent, if wanted).
   The login scopes requested by NADIA were **not** changed in Batch 8; until they are, every send is refused with
   `scope_missing`. After approval: add the scopes, reconnect the Page / account, subscribe the `messages` field.
2. Set `MESSAGING_ENABLED=true` on the server; keep `MESSAGING_HUMAN_AGENT_APPROVED` off unless Meta granted it.
3. Decide D-4 (Viewer access) and the `messages` retention policy.
4. A live test with a test Page and a tester account.

### App Review screencast outline

1. Sign in; open Settings → Integrations; connect the test Page with the messaging permission.
2. From a tester account, send a message to the Page; show it arriving in Messages (unread badge).
3. Open the conversation; type a reply; press Send; show it in the tester's Messenger.
4. Show that after 24 hours the composer is disabled with the reply-window notice.
5. Repeat 2–3 for Instagram Direct.

## Known limitations

- Messages arrive only if the Page / account is subscribed to `messages`; no history backfill.
- Instagram accounts connected through Facebook Login cannot reply (`unsupported_setup`).
- `HUMAN_AGENT` is Messenger only; Instagram has the 24-hour window only.
- No attachments in replies; no read receipts or typing indicators sent to Meta.
- P3-7 (Content AI script and insight rules) is not implemented: it is a Phase 6 item without acceptance criteria.
