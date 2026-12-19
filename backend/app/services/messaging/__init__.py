"""Messaging inbox (P1-1): Messenger and Instagram Direct, human-controlled. See docs/MESSAGING.md.

* :mod:`.window` — Meta's reply windows, enforced on the server.
* :mod:`.store` — idempotent storage of a message fetched by its Meta id (webhook worker).
* :mod:`.send` — the only path that sends a reply: every refusal is checked before anything is written or sent.
* :mod:`.drafts` — AI-assisted drafts through the AI privacy gateway; a draft is text only and is never sent by itself.
"""
