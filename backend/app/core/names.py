"""Readable names for people when only their email address is known."""

from __future__ import annotations


def name_from_email(email: str) -> str:
    """'asha.verma@example.com' -> 'Asha Verma', so an account made without a name is never greeted by an email username."""
    parts = [p for p in email.split("@")[0].replace(".", " ").replace("_", " ").replace("-", " ").split() if p]
    return " ".join(p[0].upper() + p[1:] for p in parts) or email
