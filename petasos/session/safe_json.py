"""Circular-safe, depth-limited JSON stringification, and JSON text as a scan reads it."""

from __future__ import annotations

import json
import re
from typing import Any

_DEFAULT_MAX_DEPTH = 32
_DEFAULT_MAX_SIZE = 1_000_000

_JSON_START = re.compile(r'\s*[{\["]')
_SPACE = re.compile(r"\s*")
_JSON = json.JSONDecoder()
# A line that can be JSON with an escape in it. The other lines cost no parse.
_LINE = re.compile(r'(?<![^\r\n])[^\S\r\n]*[{\["][^\r\n]*')
# One escape, or a run of the ``\uXXXX`` kind, whose surrogates belong in pairs. An
# escaped backslash is taken first, so the ``u0001`` after it stays plain text.
_ESCAPE = re.compile(r"\\(u[0-9A-Fa-f]{4}(?:\\u[0-9A-Fa-f]{4})*|.)", re.DOTALL)
_SHORT = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "/": "/"}
_WRITTEN_SHORT = {**_SHORT, "n": " \n", "r": " \r", "t": " \t"}
_STRING = re.compile(r'"(?:[^"\\]++|\\.)*+"', re.DOTALL)
# The same, or a string that the text ends inside: then nothing closes it.
_STRING_OR_OPEN = re.compile(r'"(?:[^"\\]++|\\.)*+("?)', re.DOTALL)
# A string as far as its last whole escape.
_SOUND = re.compile(r'"(?:[^"\\]++|\\u[0-9A-Fa-f]{4}|\\["\\/bfnrt])*+')
# The longest thing other than a string that a cut can fall inside: ``-Infinity``.
_LONGEST_TOKEN = 9
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
# A document, a string in it that is JSON again, and two more inside that.
_MOST_DOCUMENTS = 4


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


def _quoted(text: str) -> str:
    """``text`` with the two characters escaped that would end a string."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _document(text: str) -> list[tuple[int, int]]:
    """All of ``text`` when it is one JSON document, and otherwise nothing."""
    if _JSON_START.match(text) is None:
        return []
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return []
    return [(0, len(text))]


def _cut_short(text: str, start: int, error: json.JSONDecodeError) -> bool:
    """Whether the document from ``start`` is JSON up to where ``text`` ends.

    ``error`` is why reading it failed, and where. A cut leaves a string without
    its end, or falls inside a number or a word or between two values, at the very
    end. A quote that stands where no string may is a mistake, not a cut.
    """
    stopped = error.pos
    if error.msg.startswith("Unterminated string"):
        string = _STRING_OR_OPEN.match(text, stopped)
        if string is not None and not string.group(1):
            return True
    return start < stopped and len(text) - stopped <= _LONGEST_TOKEN


def _json_end(text: str, cut: bool = False) -> int:
    """Where the JSON at the start of ``text`` ends: one document, or several.

    With ``cut`` the text is the start of a longer one, and a document that is
    sound as far as the text goes counts to its end.
    """
    end = 0
    while start := _SPACE.match(text, end):
        try:
            _, end = _JSON.raw_decode(text, start.end())
        except json.JSONDecodeError as error:
            if cut and _cut_short(text, start.end(), error):
                return len(text)
            break
        except (ValueError, RecursionError):
            break
    return end


def _json_parts(text: str, cut: bool = False) -> list[tuple[int, int]]:
    """Where ``text`` is JSON that holds an escape: at its start, and in later lines.

    The JSON at the start may run over many lines. After it, each line is judged by
    itself and counts when all of it is JSON, whatever the lines around it are. With
    ``cut`` the text is the start of a longer one, so its last document or line need
    not be whole.
    """
    end = _json_end(text, cut)
    parts = [(0, end)] if "\\" in text[:end] else []
    for line in _LINE.finditer(text, end):
        written = line.group()
        last = cut and line.end() == len(text)
        if "\\" in written and not written[_json_end(written, last) :].strip():
            parts.append(line.span())
    return parts


def _unescaped(
    text: str,
    parts: list[tuple[int, int]],
    most: int,
    *,
    sent: bool = False,
    inner: bool = False,
    cut: bool = False,
) -> tuple[str, bool]:
    """``text`` with the escapes in ``parts`` made real, and whether that reached every one.

    ``parts`` are JSON. A string that holds such parts itself is read the same way,
    ``most`` deep. With ``sent`` a string counts only when it is one JSON document.
    ``sent`` is for a value a tool is given: a line break is then only that, without
    the space before it, so a command continued on the next line reads as one. Such
    a value holds no control byte where a JSON text within it merely writes one, as
    a saved notebook does for a colour, so there it is left out.

    With ``cut`` the text is the start of a longer one and may end inside a string.
    That string is read as far as its last whole escape, and what it holds as the
    start of a longer text too.
    """
    whole = True
    short = _SHORT if sent else _WRITTEN_SHORT

    def unescape(escape: re.Match[str]) -> str:
        code = escape.group(1)
        if len(code) == 1:
            text = short.get(code)
            if text is None:
                return escape.group(0)
        else:
            text = str(json.loads(f'"{escape.group(0)}"')).encode("utf-8", "replace").decode()
            text = _quoted(text)
        return _CONTROL.sub("", text) if sent and inner else text

    def read(string: re.Match[str]) -> str:
        written = string.group()
        if "\\" not in written:
            return written
        if not cut:
            return read_as(written, True)
        # Next to the cut there can be a few characters that are not JSON.
        try:
            if string.group(1):
                return read_as(written, True)
            sound = _SOUND.match(written)
            if sound is None:
                return written
            return read_as(written[: sound.end()] + '"', False)[:-1] + written[sound.end() :]
        except ValueError:
            return written

    def read_as(written: str, closed: bool) -> str:
        nonlocal whole
        held = str(json.loads(written, strict=False)).encode("utf-8", "replace").decode()
        if "\\" in held and (inside := _document(held) if sent else _json_parts(held, not closed)):
            if most > 1:
                real, reached = _unescaped(
                    held, inside, most - 1, sent=sent, inner=True, cut=not closed
                )
                whole = whole and reached
                return f'"{_quoted(real)}"'
            whole = False
        return _ESCAPE.sub(unescape, written)

    strings = _STRING_OR_OPEN if cut else _STRING
    done: list[str] = []
    last = 0
    for start, end in parts:
        done += text[last:start], strings.sub(read, text[start:end])
        last = end
    return "".join(done) + text[last:], whole


def sent_json(value: Any) -> str:
    """``value`` as JSON, with the characters it holds in place of their escapes.

    For scanning what a tool is given. Text over the size limit stays as written.
    """
    text = safe_json_dumps(value)
    if "\\" not in text or len(text) > _DEFAULT_MAX_SIZE:
        return text
    return _unescaped(text, [(0, len(text))], _MOST_DOCUMENTS, sent=True)[0]
