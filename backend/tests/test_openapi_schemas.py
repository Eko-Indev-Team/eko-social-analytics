"""API-DOC-1: every response model is documented with its fields (it used to be published as an empty schema `{}`).

Cause: ApiModel's wrap serializer is typed Any, and response schemas are generated from the serializer's return type.
"""

from __future__ import annotations

from app.main import create_app
from app.schemas.ai import AIJobOut
from app.schemas.auth import SessionInfoOut

from .conftest import UNREACHABLE_DB, make_settings


def _schemas() -> dict:
    return create_app(make_settings(UNREACHABLE_DB)).openapi()["components"]["schemas"]


def test_no_component_schema_is_empty():
    schemas = _schemas()
    assert [name for name, schema in schemas.items() if schema == {}] == []


def test_response_model_lists_its_camel_case_fields():
    schema = _schemas()["AIJobOut"]
    assert {"id", "kind", "status", "queuedAt"} <= set(schema["properties"])
    assert "queued_at" not in schema["properties"]


def test_omitted_when_none_fields_are_not_required():
    schema = SessionInfoOut.model_json_schema(mode="serialization", by_alias=True)
    assert {"userAgent", "ipAddress"} <= set(schema["properties"])
    assert "userAgent" not in schema.get("required", [])
    assert "id" in schema["required"]


def test_serializer_behaviour_is_unchanged():
    out = SessionInfoOut.model_validate(
        {"id": "s1", "current": True, "created_at": "a", "last_seen_at": "b", "idle_expires_at": "c",
         "absolute_expires_at": "d", "user_agent": None, "ip_address": None}
    ).model_dump(by_alias=True)
    assert "userAgent" not in out and "ipAddress" not in out
    assert out["id"] == "s1"
    assert AIJobOut.model_json_schema(mode="serialization") != {}
