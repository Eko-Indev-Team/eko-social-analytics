"""Meta webhook verification (GET challenge) and payload signatures (POST ``X-Hub-Signature-256``).

Both checks are constant-time and never echo the expected values. Each endpoint passes its own app's verify token and
app secret, so a token or signature made for one Meta app can never pass the other app's endpoint.
"""

from __future__ import annotations

import hashlib
import hmac
import re

# Meta sends an integer challenge; anything outside this safe, bounded charset is refused (never reflected back).
_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,256}$")
_SIGNATURE_RE = re.compile(r"^sha256=([0-9a-fA-F]{64})$")


def verified_challenge(mode: str | None, token: str | None, challenge: str | None, expected_token: str) -> str | None:
    """The challenge to echo back when the subscription request is valid, else None (→ 403)."""
    if mode != "subscribe" or not token or not challenge or not _CHALLENGE_RE.fullmatch(challenge):
        return None
    if not hmac.compare_digest(token.encode("utf-8"), expected_token.encode("utf-8")):
        return None
    return challenge


def signature_valid(body: bytes, header: str | None, app_secret: str) -> bool:
    """HMAC-SHA256 of the *raw* request body with the app secret, compared with ``sha256=<hex>`` in constant time."""
    match = _SIGNATURE_RE.fullmatch((header or "").strip())
    if match is None:
        return False
    expected = hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, match.group(1).lower())


def sign(body: bytes, app_secret: str) -> str:
    """``X-Hub-Signature-256`` value for ``body`` (tests and the manual test commands)."""
    return "sha256=" + hmac.new(app_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
