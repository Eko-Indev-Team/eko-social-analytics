"""AC-X-6: every route that docs/API_CALLERS.md lists as API-only still exists, so the register cannot go stale."""
from __future__ import annotations

import re
from pathlib import Path

from app.main import create_app

from .conftest import UNREACHABLE_DB, make_settings

DOC = Path(__file__).resolve().parents[2] / "docs" / "API_CALLERS.md"
ROW = re.compile(r"^\| (GET|POST|PUT|PATCH|DELETE) \| (/\S+) \|", re.MULTILINE)


def test_api_only_routes_exist():
    rows = ROW.findall(DOC.read_text(encoding="utf-8"))
    assert len(rows) >= 10
    paths = create_app(make_settings(UNREACHABLE_DB)).openapi()["paths"]
    prefix = "/api/v1"
    missing = [f"{m} {p}" for m, p in rows if m.lower() not in paths.get(prefix + p, {})]
    assert not missing, f"docs/API_CALLERS.md lists routes that do not exist: {missing}"
