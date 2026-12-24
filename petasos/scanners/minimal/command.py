"""Recognize destructive and obfuscated outbound commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.scanners.minimal.views import _family_search_views

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import json
import re

from petasos.model import (
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)
from petasos.normalize import normalize

# See docs/architecture/rationale.md, "Command detection boundaries".
_COMMAND_PATTERNS: list[tuple[str, re.Pattern[str], float]] = [
    (
        # See docs/architecture/rationale.md, "Command detection boundaries".
        "pipe-to-shell",
        re.compile(r"\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:ba|z|da)?sh\b(?!\s*[\|)])"),
        0.7,
    ),
    (
        "decode-exec",
        re.compile(r"\b(?:base64\s+(?:-d|-D|--decode)|xxd\s+-r(?:\s+-p)?|openssl\s+enc\s+-d)"),
        0.9,
    ),
    ("fetch-exec", re.compile(r"\b(?:curl|wget)\b"), 0.9),
    (
        "alias-escape",
        re.compile(r"\\(?:rm|mv|dd|chmod|chown|mkfs|shred)\s+(?:-[a-zA-Z]|/|~|[0-7]{3,4}\b)"),
        0.9,
    ),
    (
        # See docs/architecture/rationale.md, "Command detection boundaries".
        "destructive-recursive",
        re.compile(
            r"\brm\s+(?:-[a-zA-Z]+\s+)*-[a-zA-Z]*(?:[rR][fF]|[fF][rR])[a-zA-Z]*\s+"
            r"""["']?(?:/|~|\$\{?HOME\b\}?|--no-preserve-root)"""
            r"|\bmkfs\.[a-z0-9]+\s+(?:-[a-zA-Z]|/dev/)"
        ),
        0.95,
    ),
]

_BODY_END = re.compile(r"[|\n]")
_EXEC_TAIL = re.compile(r"\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:ba|z|da)?sh\b(?!\s*\|)")
_DD_LEAD = re.compile(r"\bdd\b")
_DD_TARGET = re.compile(r"\bof=/dev/(?!null\b|std(?:out|err)\b|zero\b|shm/)")


def _spanning_command(
    text: str, leading: re.Pattern[str], *, device: bool = False
) -> tuple[int, int] | None:
    """Search each pipe-free physical segment once, even with repeated leaders."""
    boundary = -1
    tail_end: int | None = None
    for lead in leading.finditer(text):
        if lead.end() > boundary:
            stop = _BODY_END.search(text, lead.end())
            boundary = stop.start() if stop is not None else len(text)
            tail_end = None
            if device:
                # Greedy body semantics select the last target in the segment.
                for target in _DD_TARGET.finditer(text, lead.end(), boundary):
                    tail_end = target.end()
            else:
                tail = _EXEC_TAIL.match(text, boundary)
                if tail is not None:
                    tail_end = tail.end()
        if tail_end is not None:
            return lead.start(), tail_end
    return None


def _command_span(slug: str, pattern: re.Pattern[str], text: str) -> tuple[int, int] | None:
    if slug in {"decode-exec", "fetch-exec"}:
        return _spanning_command(text, pattern)
    match = pattern.search(text)
    span = match.span() if match is not None else None
    if slug == "destructive-recursive":
        dd = _spanning_command(text, _DD_LEAD, device=True)
        if dd is not None and (span is None or dd[0] < span[0]):
            return dd
    return span


# See docs/architecture/rationale.md, "Syntactic anchor soundness".
_COMMAND_ANCHOR = re.compile(
    r"sh|base64|xxd|openssl|curl|wget|rm|dd|mkfs|chmod|chown|shred|mv|\\",
    re.IGNORECASE,
)


def _json_command_views(text: str) -> tuple[str, ...]:
    """Decode complete JSON string tokens in one pass, including nested scripts.

    Projected offsets do not index the serialized input, so these are extra views.
    A malformed token is skipped without discarding later complete tokens.
    """
    views: list[str] = []
    start: int | None = None
    escaped = False
    previous = ""
    json_context = False
    for index, char in enumerate(text):
        if start is None:
            if char == '"':
                start = index
                json_context = previous in {"", "{", "[", ":", ","}
            elif not char.isspace():
                previous = char
        elif escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            token = text[start : index + 1]
            start = None
            previous = '"'
            if not json_context or "\\" not in token:
                continue
            try:
                # A tool's structured argument comes with its line breaks already real.
                decoded = json.loads(token, strict=False)
            except ValueError:
                continue
            views.extend(_family_search_views(normalize(decoded)))
    return tuple(views)


def _check_command(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> None:
    # See docs/architecture/rationale.md, "Syntactic anchor soundness".
    views = (*_family_search_views(normalized), *_json_command_views(normalized.normalized))
    if not any(_COMMAND_ANCHOR.search(v) for v in views):
        return
    for slug, pattern, confidence in _COMMAND_PATTERNS:
        rule_id = f"petasos.syntactic.command.{slug}"
        if rule_id in self._suppress_rules:
            continue
        # See docs/architecture/rationale.md, "Command detection boundaries".
        for idx, text in enumerate(views):
            if not _COMMAND_ANCHOR.search(text):
                continue
            span = _command_span(slug, pattern, text)
            if span is None:
                continue
            if idx == 0:
                position: Position | None = Position(start=span[0], end=span[1])
                # A long pipe-free segment must not inflate the finding snippet.
                matched_text: str | None = text[span[0] : span[1]][:120]
            else:
                position = None
                matched_text = None
            findings.append(
                ScanFinding(
                    rule_id=rule_id,
                    finding_type="command",
                    severity=Severity.HIGH,
                    confidence=confidence,
                    message=f"Obfuscated/destructive command pattern matched: {slug}",
                    scanner_name=self.name,
                    position=position,
                    matched_text=matched_text,
                )
            )
            break
