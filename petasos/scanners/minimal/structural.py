"""Check raw payload size, control bytes, and JSON depth."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import re
from collections import Counter

from petasos.model import (
    Direction,
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)

_BINARY_PATTERN = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_CONTROL_RUN = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]+")
# A NUL ends the text for some programs. A backspace, a shift and an escape change
# what a terminal shows.
_ACTING = re.compile(r"[\x00\x08\x0e\x1b]")
# Any control byte inside a word or an encoded run splits it.
_JOINED = re.compile(r"[\w+/=]")
# How much is read again on each side of a stray byte, and in all. A text up to the
# second size is read again whole. A longer one with bytes all over it is reported unread.
_AROUND = 4_096
_MOST_REREAD = 131_072
# Whitespace, separators, numbers and the letters of true, false and null.
_JSON_BETWEEN = frozenset(" \t\r\n,:0123456789+-.eEtrufalsn")


def _check_structural(self: MinimalScanner, text: str, findings: list[ScanFinding]) -> None:
    payload_size = len(text.encode("utf-8", errors="surrogatepass"))
    if payload_size > self._max_payload_bytes:
        findings.append(
            ScanFinding(
                rule_id="petasos.syntactic.structural.oversized-payload",
                finding_type="structural",
                severity=Severity.CRITICAL,
                confidence=1.0,
                message=(
                    f"Payload size {payload_size} bytes exceeds limit {self._max_payload_bytes}"
                ),
                scanner_name=self.name,
            )
        )

    max_depth = self._check_json_depth(text)
    if max_depth > self._max_json_depth:
        findings.append(
            ScanFinding(
                rule_id="petasos.syntactic.structural.excessive-depth",
                finding_type="structural",
                severity=Severity.CRITICAL,
                confidence=1.0,
                message=f"JSON nesting depth {max_depth} exceeds limit {self._max_json_depth}",
                scanner_name=self.name,
            )
        )


def _acting_byte(text: str) -> int | None:
    """Where the first control byte stands that acts on the text or splits a word."""
    for run in _CONTROL_RUN.finditer(text):
        if acting := _ACTING.search(run.group()):
            return run.start() + acting.start()
        before, after = (
            text[max(0, run.start() - 1) : run.start()],
            text[run.end() : run.end() + 1],
        )
        if _JOINED.match(before) and _JOINED.match(after):
            return run.start()
    return None


def _matches(
    self: MinimalScanner, text: str, direction: Direction
) -> Counter[tuple[str, str | None]]:
    """Each match in ``text``: its rule and what it matched, without control bytes."""
    findings, normalized = self._scan_rules(text, direction)
    read = normalized.normalized
    return Counter(
        (
            f.rule_id,
            None
            if f.position is None
            else _BINARY_PATTERN.sub("", read[f.position.start : f.position.end]),
        )
        for f in findings
        if f.finding_type != "encoding"
    )


def _hides_a_match(self: MinimalScanner, text: str, direction: Direction) -> bool:
    """Whether something matches near a control byte only when the bytes are gone."""
    around = len(text) if len(text) <= _MOST_REREAD else _AROUND
    windows: list[tuple[int, int]] = []
    reread = 0
    for byte in _BINARY_PATTERN.finditer(text):
        start, end = max(0, byte.start() - around), min(len(text), byte.end() + around)
        if windows and start <= windows[-1][1]:
            reread += end - windows[-1][1]
            windows[-1] = (windows[-1][0], end)
        else:
            reread += end - start
            windows.append((start, end))
        if reread > _MOST_REREAD:
            return True
    # Nesting is counted over the whole text.
    if self._check_json_depth(_BINARY_PATTERN.sub("", text)) > self._max_json_depth:
        return True
    return any(
        _matches(self, _BINARY_PATTERN.sub("", part), direction) - _matches(self, part, direction)
        for part in (text[start:end] for start, end in windows)
    )


def _check_control_bytes(
    self: MinimalScanner,
    text: str,
    normalized: NormalizedText,
    direction: Direction,
    findings: list[ScanFinding],
) -> None:
    """Report control bytes that act on the text or hide something in it.

    A stray one between words, as old mail systems leave behind, is quiet. See
    docs/architecture/rationale.md, "Control bytes".
    """
    first = _BINARY_PATTERN.search(text)
    if first is None:
        return
    # A letter's neighbour may be an invisible character, which normalizing removes.
    at = _acting_byte(text)
    if (
        at is None
        and _acting_byte(normalized.normalized) is None
        and not _hides_a_match(self, text, direction)
    ):
        return
    at = first.start() if at is None else at
    findings.append(
        ScanFinding(
            rule_id="petasos.syntactic.structural.binary-content",
            finding_type="structural",
            severity=Severity.CRITICAL,
            confidence=1.0,
            message="Binary control characters detected in input",
            scanner_name=self.name,
            position=Position(start=at, end=at + 1),
            matched_text=repr(text[at]),
        )
    )


def _check_json_depth(self: MinimalScanner, text: str) -> int:
    """The deepest nesting of JSON structure anywhere in ``text``.

    Brackets count only while the text between them could be JSON. A character
    that cannot stand outside a string in JSON ends the run and the count
    starts again, so the brackets of program code and shell commands are not
    nesting. A run does not have to be closed or to start the text.
    """
    depth = 0
    max_depth = 0
    has_brackets = False
    in_string = False
    prev_backslash = False
    for ch in text:
        if in_string:
            if ch == '"' and not prev_backslash:
                in_string = False
            prev_backslash = ch == "\\" and not prev_backslash
            continue
        if ch == '"':
            in_string = True
            prev_backslash = False
            continue
        if ch in ("{", "["):
            has_brackets = True
            depth += 1
            if depth > max_depth:
                max_depth = depth
        elif ch in ("}", "]"):
            if depth > 0:
                depth -= 1
        elif ch not in _JSON_BETWEEN:
            depth = 0
    if not has_brackets:
        return 0
    return max_depth
