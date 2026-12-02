"""Circular-safe, depth-limited JSON stringification."""

from __future__ import annotations

import json
from typing import Any

_DEFAULT_MAX_DEPTH = 32
_DEFAULT_MAX_SIZE = 1_000_000


def safe_json_dumps(
    value: Any,
    *,
    max_depth: int = _DEFAULT_MAX_DEPTH,
    max_size: int = _DEFAULT_MAX_SIZE,
) -> str:
    """Stringify *value* without raising on circular refs, deep nesting, or
    non-serializable types.  Returns a truncated/placeholder string on any
    failure -- never throws."""
    seen: set[int] = set()
    remaining = max(0, max_size)
    limited = False

    def _default(obj: object) -> str:
        try:
            return str(obj)
        except Exception:
            return f"[Unserializable: {type(obj).__name__}]"

    def _bounded_text(text: str) -> str:
        nonlocal remaining, limited
        if len(text) > remaining:
            limited = True
            text = text[:remaining]
        remaining -= len(text)
        return text

    def _walk(obj: Any, depth: int) -> Any:
        nonlocal remaining, limited
        if remaining <= 0:
            limited = True
            return "[Size limit]"
        remaining -= 1
        if depth > max_depth:
            return "[Depth limit]"
        if isinstance(obj, dict):
            obj_id = id(obj)
            if obj_id in seen:
                return "[Circular]"
            seen.add(obj_id)
            try:
                result: dict[Any, Any] = {}
                collisions: set[Any] = set()
                for key, item in obj.items():
                    if remaining <= 0:
                        limited = True
                        break
                    safe_key = (
                        key
                        if isinstance(key, (str, int, float, bool, type(None)))
                        else _default(key)
                    )
                    if isinstance(safe_key, str):
                        safe_key = _bounded_text(safe_key)
                    walked = _walk(item, depth + 1)
                    if safe_key in result:
                        # Coercing unusual keys must not overwrite another value.
                        if safe_key not in collisions:
                            result[safe_key] = [result[safe_key]]
                            collisions.add(safe_key)
                        result[safe_key].append(walked)
                    else:
                        result[safe_key] = walked
                return result
            finally:
                seen.discard(obj_id)
        if isinstance(obj, (list, tuple)):
            obj_id = id(obj)
            if obj_id in seen:
                return "[Circular]"
            seen.add(obj_id)
            try:
                items = []
                for item in obj:
                    if remaining <= 0:
                        limited = True
                        break
                    items.append(_walk(item, depth + 1))
                return items
            finally:
                seen.discard(obj_id)
        if isinstance(obj, str):
            return _bounded_text(obj)
        if not isinstance(obj, (int, float, bool, type(None))):
            return _bounded_text(_default(obj))
        return obj

    try:
        sanitized = _walk(value, 0)
        text = json.dumps(sanitized, default=_default)
    except Exception:
        return '"[Unserializable]"'

    if limited:
        # Preserve the length signal used by parameter rendering to report truncation.
        return text[:max_size].ljust(max_size) + "...[truncated]"
    if len(text) > max_size:
        return text[:max_size] + "...[truncated]"
    return text
