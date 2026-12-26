"""ENV-DOC-1 (Batch 11): every setting the API reads is documented in docs/ENVIRONMENT.md, so a release cannot depend on
an environment variable nobody has written down. No database or network is needed."""
from __future__ import annotations

import re
from pathlib import Path

from app.core.config import Settings

DOC = Path(__file__).resolve().parents[2] / "docs" / "ENVIRONMENT.md"


def _env_names(name: str, field) -> set[str]:
    alias = field.validation_alias or field.alias
    if alias is None:
        return {name.upper()}
    if isinstance(alias, str):
        return {alias.upper()}
    return {str(choice).upper() for choice in getattr(alias, "choices", [alias])}


def test_every_setting_is_documented():
    documented = set(re.findall(r"`([A-Z][A-Z0-9_]{2,})`", DOC.read_text(encoding="utf-8")))
    missing = sorted(name.upper() for name, field in Settings.model_fields.items()
                     if not _env_names(name, field) & documented)
    assert missing == [], f"settings missing from docs/ENVIRONMENT.md: {missing}"


def test_secret_settings_are_marked_secret_in_the_reference():
    text = DOC.read_text(encoding="utf-8")
    secret_fields = [name.upper() for name, field in Settings.model_fields.items() if "SecretStr" in str(field.annotation)]
    assert secret_fields
    unmarked = [n for n in secret_fields
                if not any(f"`{n}`" in line and "Secret" in line for line in text.splitlines())]
    assert unmarked == [], f"secret settings not marked Secret: {unmarked}"
