"""X-12 (AC-X-12, AC-P1-2b): every metric field the API returns has an entry in docs/METRICS.md.

The API's response models are walked route by route (FastAPI's OpenAPI output schemas are empty for ``ApiModel``
because of its wrap serializer, so the models themselves are read, in validation mode, with their JSON aliases). Every
field whose name matches the metric naming rule below must be either

* a row in a metric table of docs/METRICS.md (first cell `` `Schema.field` ``, a status from the vocabulary), or
* a row in a "Not metrics" table, with the reason it is not one.

A new metric field without an entry fails this test, and so does an entry for a field the API no longer returns. No
database is needed: the application is built with a placeholder URL and never connects.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import TypeAdapter

DOC = Path(__file__).resolve().parents[2] / "docs" / "METRICS.md"

# The naming rule (case-insensitive, on the JSON field name). Kept deliberately broad: a field that matches but is not
# a metric is listed under "Not metrics" with its reason, rather than silently skipped.
METRIC_NAME = re.compile(
    r"(reach|impression|views?$|plays|likes?$|likecount|comments$|commentscount|commentcount|shares$|saved$|saves$|engag|follower|"
    r"follows|fancount|mediacount|spend|^cp[lcm]$|ctr$|frequency|leads?$|clicks|interactions|rate$|cost|watch|retention|pageviews|"
    r"signups|results|delta|pct$|pts$|total)",
    re.IGNORECASE,
)
STATUS_WORDS = ("actual", "calculated", "estimate", "sample", "count")
ROW = re.compile(r"^\|\s*`([A-Za-z0-9_]+\.[A-Za-z0-9_]+)`\s*\|(.*)$")


def _routes(app):
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            yield from route.effective_route_contexts()
        else:
            yield route


def api_metric_fields() -> dict[str, set[str]]:
    from app.core.config import Settings
    from app.main import create_app

    app = create_app(Settings(database_url="postgresql+psycopg://metrics:doc@127.0.0.1:9/metrics_doc"))  # never connected
    found: dict[str, set[str]] = {}
    for route in _routes(app):
        model = getattr(route, "response_model", None)
        if model is None:
            continue
        schema = TypeAdapter(model).json_schema(mode="validation", by_alias=True, ref_template="#/$defs/{model}")
        defs = dict(schema.get("$defs", {}))
        if "properties" in schema:
            defs[schema.get("title", "<root>")] = schema
        for name, definition in defs.items():
            for field in definition.get("properties", {}):
                if METRIC_NAME.search(field):
                    found.setdefault(f"{name}.{field}", set()).add(getattr(route, "path", "?"))
    return found


def doc_rows() -> tuple[dict[str, list[str]], dict[str, str]]:
    """(metric rows: field → cells after the first, not-metric rows: field → reason)."""
    metrics: dict[str, list[str]] = {}
    not_metrics: dict[str, str] = {}
    section_not_metric = False
    duplicates = []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            section_not_metric = "not metrics" in line.lower()
            continue
        m = ROW.match(line)
        if not m:
            continue
        field, rest = m.group(1), m.group(2)
        cells = [c.strip() for c in rest.rstrip().rstrip("|").split("|")]
        if field in metrics or field in not_metrics:
            duplicates.append(field)
        if section_not_metric:
            not_metrics[field] = cells[0] if cells else ""
        else:
            metrics[field] = cells
    assert duplicates == [], f"documented twice: {duplicates}"
    return metrics, not_metrics


@pytest.fixture(scope="module")
def inventory():
    return api_metric_fields(), *doc_rows()


def test_the_walk_sees_the_api(inventory):
    api, _, _ = inventory
    assert len(api) > 200  # not a vacuous walk
    for field in ("SyncedContentMetricsOut.reach", "DashboardKpisOut.impressions", "FacebookPostOut.reach", "AdsSummaryOut.spend"):
        assert field in api


def test_every_metric_field_has_an_entry(inventory):
    api, metrics, not_metrics = inventory
    undocumented = sorted(f for f in api if f not in metrics and f not in not_metrics)
    assert undocumented == [], "Add these to docs/METRICS.md (a metric table, or 'Not metrics' with the reason):\n" + "\n".join(
        f"{f}  ({', '.join(sorted(api[f]))})" for f in undocumented)


def test_no_entry_for_a_field_the_api_does_not_return(inventory):
    api, metrics, not_metrics = inventory
    stale = sorted(f for f in [*metrics, *not_metrics] if f not in api)
    assert stale == [], f"docs/METRICS.md documents fields the API no longer returns: {stale}"


def test_every_entry_is_complete(inventory):
    _, metrics, not_metrics = inventory
    incomplete = {f: c for f, c in metrics.items() if len(c) != 6 or any(not cell for cell in c)}
    assert incomplete == {}, "Metric rows need: Status | Source | Calculation | Period | Aggregation | Null means"
    bad_status = {f: c[0] for f, c in metrics.items() if not any(word in c[0].lower() for word in STATUS_WORDS)}
    assert bad_status == {}, f"Status must say actual, calculated, estimate, sample or count: {bad_status}"
    assert all(reason for reason in not_metrics.values()), "Every 'Not metrics' row needs a reason"


def test_the_naming_rule_flags_a_new_metric(inventory):
    """The rule itself: a plausible new metric name is caught, so it could not be added without an entry."""
    for name in ("reach", "videoViews", "avgWatchTime", "engagementRate", "costPerLead", "likeCount", "newFollowers", "spend", "ctr"):
        assert METRIC_NAME.search(name), name
    for name in ("id", "name", "status", "capturedAt", "permalink"):
        assert not METRIC_NAME.search(name), name
