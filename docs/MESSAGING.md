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

## Messaging permissions at login (optional scopes)

NADIA now asks for the messaging permissions too, but as **optional** ones: connecting works without them, and a
connection without them shows no "missing permission" warning (`missing_scopes`, the ops watchdog). Without them, replies
and the import are refused / skipped with `scope_missing`.

| Login | What asks for the permission | Permission |
|---|---|---|
| Facebook Page, plain OAuth (no `FACEBOOK_CONFIG_ID`) | `FACEBOOK_DEFAULT_SCOPES` / `FACEBOOK_OAUTH_SCOPES` in code | `pages_messaging` |
| Facebook Page, Facebook Login for Business (`FACEBOOK_CONFIG_ID`, app **Kiosk_ad_maker**) | the login **configuration** in the Meta dashboard | `pages_messaging` (+ `pages_manage_metadata`, already used for webhooks) |
| Instagram, Instagram Login (legacy, no `INSTAGRAM_CONFIG_ID`) | `INSTAGRAM_OAUTH_SCOPES` default in code | `instagram_business_manage_messages` |
| Instagram, unified login (`INSTAGRAM_CONFIG_ID`, app **SocialBoard**) | the login **configuration** in the Meta dashboard | `instagram_manage_messages` (+ `instagram_basic`, `pages_show_list`, `pages_manage_metadata`; the linked Facebook Page must be among the assets picked) |

**Manual step for the owner (not code):** when a login uses a `config_id`, Meta takes the permissions from the
configuration, not from NADIA's `scope` list. Add the permission to both configurations in the Meta App Dashboard
(Facebook Login for Business → Configurations): Kiosk_ad_maker's Facebook Login for Business configuration needs
`pages_messaging`; SocialBoard's Instagram (unified) configuration needs `instagram_manage_messages`, `instagram_basic`,
`pages_show_list` and `pages_manage_metadata`, with the Facebook Page linked to each Instagram account selected as an
asset (the import reads that Page's conversations). Then reconnect the
Page / account so the new permission is granted. Advanced Access (App Review) is needed before people without a role
on the app can be messaged or imported.

## Import old conversations

Webhooks only bring messages sent after the subscription. **Messages → Import old conversations** (`POST
/messaging/import`, permission `messages:reply`; `GET /messaging/import` shows the latest run, `messages:read`) queues a
background job (`services/messaging/history.py`, Celery task `nadia.messaging.import_history`, run ids `mir_…`, table
`messaging_import_runs`, one queued / running run per workspace; a second click returns the same run).

- Refused with 409 `messaging_disabled` while `MESSAGING_ENABLED` is off and 409 `demo_workspace` in the demonstration
  workspace (checked when queued and again by the worker); 503 `messaging_import_unavailable` when the server has no job
  queue. It only reads from Meta, so it runs in read-only integration mode.
- Each message is stored through `store_fetched` (unique per workspace + message id, so a rerun or a message that also came
  by webhook is stored once) with `count_unread=False`: old chats never raise the unread badge. No
  `direct_message.received` event is emitted and the agents' `direct_messages` table is not written, so the DM Responder
  never answers an old chat.
- Caps: `MESSAGING_IMPORT_MAX_CONVERSATIONS` (default 100, 1–1000; conversations per run over all accounts) and
  `MESSAGING_IMPORT_MAX_MESSAGES` (default 20, 1–20; newest messages per conversation). `counts.capped` says the cap
  stopped it with more left at Meta.
- Meta's rate limit (codes 4, 17, 32, 613, 80006) stops the run as `failed` / `rate_limited`; what was read is kept
  (committed per conversation). Token / permission errors stop that account only (`token_invalid`, `permission_denied`).
  A message Meta no longer serves (older than its 20 most recent) is counted as `skipped`.
- Instagram connected through Facebook Login (unified): Meta serves those conversations only to the **linked Facebook
  Page's access token**. The job lists the Pages of the stored token (`GET /me/accounts?fields=id,access_token,
  instagram_business_account{id}`), takes the Page whose `instagram_business_account.id` is the account, and reads
  `GET /<PAGE_ID>/conversations?platform=instagram` and the messages with that Page token on graph.facebook.com. The
  Page token stays in memory for the run: it is never stored or logged.
- Accounts skipped, with the reason in `counts.accounts[].status`: `scope_missing` (unified: no
  `instagram_manage_messages`), `no_linked_page` (unified: no Page of the token is linked to the account),
  `permission_denied` / `token_invalid`, `token_expired` / `token_unreadable`, `not_configured`.

### Meta API used (verified against Meta's docs on 2026-12-28; not yet tried against a live app)

- Facebook Page: `GET graph.facebook.com/<version>/<PAGE_ID>/conversations?platform=messenger&fields=id,updated_time&limit=&after=`
  with the Page token — <https://developers.facebook.com/docs/messenger-platform/conversations>,
  <https://developers.facebook.com/docs/graph-api/reference/page/conversations/> (params `platform`, `user_id`, `folder`;
  "time-based pagination is not available", so paging is by `after` cursor; `limit` is Graph's generic cursor paging,
  not listed on that page; errors 613 and 80006 are the rate limits).
- Instagram (Instagram Login): `GET graph.instagram.com/<version>/<IG_ID>/conversations?platform=instagram` with the
  account token — <https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/conversations-api>
  (permissions `instagram_business_basic`, `instagram_business_manage_messages`).
- Instagram (unified, Facebook Login): Page access token from `GET /me/accounts` (each Page with its `access_token`;
  or `GET /<PAGE_ID>?fields=access_token`), then `GET graph.facebook.com/<version>/<PAGE_ID>/conversations?platform=instagram`
  — <https://developers.facebook.com/documentation/business-messaging/instagram-messaging/get-started> ("you will need
  to use the associated Page access token"; permissions `instagram_basic`, `instagram_manage_messages`,
  `pages_manage_metadata`; the account must allow access to messages under Connected Tools),
  <https://developers.facebook.com/docs/messenger-platform/conversations>. The docs do not name the Page-lookup field;
  NADIA matches on the Page's `instagram_business_account` (already used for Facebook Pages). Business Integration
  System User tokens reach only the assets the client picked —
  <https://developers.facebook.com/docs/facebook-login/facebook-login-for-business>. Not yet tried against a live app.
- Message ids: `GET /<CONVERSATION_ID>?fields=messages` (ids and `created_time`, newest first); details:
  `GET /<MESSAGE_ID>?fields=id,created_time,from,to,message,attachments` (the same call the webhooks use).
- **Limits Meta documents:** details only for the **20 most recent messages** of a conversation (older ones answer
  "message has been deleted"); conversations in the Requests folder inactive for over **30 days** are not returned;
  shares carry only the image / video URL; people without a role need Advanced Access.

## Before this can be used with real customers (not done; needs separate approval)

1. Meta App Review for `pages_messaging` and `instagram_business_manage_messages` (and Human Agent, if wanted).
   The scopes are now requested as optional ones (above); add them to the two Meta login configurations by hand,
   reconnect the Page / account, subscribe the `messages` field.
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

- New messages arrive only if the Page / account is subscribed to `messages`. Old ones come only from the import, and
  only Meta's 20 most recent per conversation; a unified Instagram account is imported only through its linked Page.
- Instagram accounts connected through Facebook Login cannot reply (`unsupported_setup`).
- `HUMAN_AGENT` is Messenger only; Instagram has the 24-hour window only.
- No attachments in replies; no read receipts or typing indicators sent to Meta.
- P3-7 (Content AI script and insight rules) is not implemented: it is a Phase 6 item without acceptance criteria.
