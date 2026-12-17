"""Small JSON Schema subset. No $ref, no regex, so a buyer cannot hang the checker."""

from __future__ import annotations

_TYPES = {"object", "array", "string", "number", "integer", "boolean"}
_KEYS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "enum",
    "items",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
}


def accept_schema(schema: object, depth: int = 0) -> bool:
    if depth > 6 or not isinstance(schema, dict):
        return False
    if schema.get("type") not in _TYPES:
        return False
    if any(key not in _KEYS for key in schema):
        return False
    kind = schema["type"]
    if "enum" in schema and not isinstance(schema["enum"], list):
        return False
    if kind == "object":
        props = schema.get("properties", {})
        if not isinstance(props, dict):
            return False
        if any(not isinstance(name, str) or not accept_schema(sub, depth + 1) for name, sub in props.items()):
            return False
        required = schema.get("required", [])
        if not isinstance(required, list) or any(not isinstance(name, str) for name in required):
            return False
        if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
            return False
    if kind == "array":
        if "items" in schema and not accept_schema(schema["items"], depth + 1):
            return False
        for key in ("minItems", "maxItems"):
            if key in schema and (isinstance(schema[key], bool) or not isinstance(schema[key], int)):
                return False
    if kind == "string":
        for key in ("minLength", "maxLength"):
            if key in schema and (isinstance(schema[key], bool) or not isinstance(schema[key], int) or schema[key] < 0):
                return False
    if kind in {"number", "integer"}:
        for key in ("minimum", "maximum"):
            if key in schema and isinstance(schema[key], bool) or key in schema and not isinstance(schema[key], (int, float)):
                return False
    return True


def matches(schema: dict, value: object) -> bool:
    if "enum" in schema and value not in schema["enum"]:
        return False
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict):
            return False
        required = schema.get("required", [])
        if any(name not in value for name in required):
            return False
        props = schema.get("properties", {})
        if schema.get("additionalProperties", True) is False and any(name not in props for name in value):
            return False
        for name, sub in props.items():
            if name in value and not matches(sub, value[name]):
                return False
        return True
    if kind == "array":
        if not isinstance(value, list):
            return False
        if "minItems" in schema and len(value) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return False
        if "items" in schema and any(not matches(schema["items"], item) for item in value):
            return False
        return True
    if kind == "string":
        if not isinstance(value, str):
            return False
        if "minLength" in schema and len(value) < schema["minLength"]:
            return False
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            return False
        return True
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        return _in_range(schema, value)
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        return _in_range(schema, value)
    if kind == "boolean":
        return isinstance(value, bool)
    return False


def _in_range(schema: dict, value: int | float) -> bool:
    if "minimum" in schema and value < schema["minimum"]:
        return False
    if "maximum" in schema and value > schema["maximum"]:
        return False
    return True
