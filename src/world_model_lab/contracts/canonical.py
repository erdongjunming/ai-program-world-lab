from __future__ import annotations

import hashlib
import json
import math
from typing import cast

from .ports import PortError
from .types import JsonValue, State


MAX_JSON_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 32


def _check_json(value: object, depth: int = 0) -> None:
    if value is None or type(value) in (bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise PortError("schema_mismatch", "JSON numbers must be finite")
        return
    if type(value) is str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise PortError("schema_mismatch", "JSON strings must be valid UTF-8") from exc
        return
    if type(value) not in (list, dict):
        raise PortError("schema_mismatch", "Value is not a JSON value")
    if depth >= MAX_JSON_DEPTH:
        raise PortError("schema_mismatch", "JSON nesting exceeds 32 containers")
    if isinstance(value, dict):
        for key, item in value.items():
            if type(key) is not str:
                raise PortError("schema_mismatch", "JSON object keys must be strings")
            _check_json(key, depth + 1)
            _check_json(item, depth + 1)
    else:
        for item in cast(list[object], value):
            _check_json(item, depth + 1)


def canonical_json(value: JsonValue) -> str:
    _check_json(value)
    try:
        payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        if len(payload.encode("utf-8")) > MAX_JSON_BYTES:
            raise PortError("schema_mismatch", "JSON exceeds 1 MiB")
        return payload
    except (ValueError, TypeError, UnicodeEncodeError, RecursionError) as exc:
        raise PortError("schema_mismatch", "Value cannot be encoded as bounded UTF-8 JSON") from exc


def state_id(state: State) -> str:
    from .validation import validate_object

    validate_object("State", state)
    payload = canonical_json(cast(JsonValue, state))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
