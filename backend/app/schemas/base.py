"""Schema base: camelCase JSON (matching frontend/src/types) with TypeScript-style optional fields.

TypeScript distinguishes ``field?: T`` (key absent) from ``field: T | null`` (key present, null).
Fields listed in a model's ``__omit_if_none__`` are dropped from the JSON when ``None``; every
other field — including nullable ones — is always emitted.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, GetJsonSchemaHandler, model_serializer
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)

    __omit_if_none__: ClassVar[frozenset[str]] = frozenset()

    @model_serializer(mode="wrap")
    def _omit_optional(self, handler: Any) -> Any:
        data = handler(self)
        if not self.__omit_if_none__ or not isinstance(data, dict):
            return data
        for name in self.__omit_if_none__:
            field = type(self).model_fields[name]
            key = field.alias or name
            if key in data and data[key] is None:
                del data[key]
        return data

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        """API-DOC-1: document the fields, not the serializer.

        The wrap serializer above is typed ``Any`` (it only drops listed ``None`` keys), and response schemas are built in
        serialization mode from the serializer's return type, so every response model was published as ``{}``. Build the
        schema from the model's fields instead (camelCase aliases); keys in ``__omit_if_none__`` are not required.
        """
        if core_schema.get("serialization") is not None:
            core_schema = {key: value for key, value in core_schema.items() if key != "serialization"}  # type: ignore[assignment]
        schema = handler(core_schema)
        if cls.__omit_if_none__:
            target = handler.resolve_ref_schema(schema)
            omitted = {cls.model_fields[name].alias or name for name in cls.__omit_if_none__ if name in cls.model_fields}
            if "required" in target:
                target["required"] = [key for key in target["required"] if key not in omitted]
                if not target["required"]:
                    del target["required"]
        return schema


def optional(*names: str) -> frozenset[str]:
    return frozenset(names)


def num(value: float | int | None) -> float | int | None:
    """Emit integral floats as ints (2840000.0 → 2840000) so JSON matches the TypeScript demo data."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


# Loose JSON document type for presentation payloads stored as JSONB.
JsonDoc = dict[str, Any]


def ev(value: object) -> object:
    """Enum → its string value; plain strings pass through (attributes set from request bodies are str
    until the row is reloaded)."""
    return getattr(value, "value", value)
