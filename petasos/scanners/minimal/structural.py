"""Check raw payload size, control bytes, and JSON depth."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import re

from petasos.model import (
    Direction,
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)

_BINARY_PATTERN = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
# A NUL ends the text for some programs. A backspace, a shift and an escape change
# what a terminal shows. Any control byte between two letters splits a word.
_ACTS = re.compile(r"[\x00\x08\x0e\x1b]|(?<=\w)[\x01-\x07\x0f-\x1a\x1c-\x1f\x7f]+(?=\w)")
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
    acts = _ACTS.search(text) or _ACTS.search(normalized.normalized)
    if acts is None:
        seen = {f.rule_id for f in findings}
        without = self._scan_impl(_BINARY_PATTERN.sub("", text), direction)
        if all(f.rule_id in seen or f.finding_type == "encoding" for f in without):
            return
    m = _ACTS.search(text) or first
    byte = text[m.start()]
    findings.append(
        ScanFinding(
            rule_id="petasos.syntactic.structural.binary-content",
            finding_type="structural",
            severity=Severity.CRITICAL,
            confidence=1.0,
            message="Binary control characters detected in input",
            scanner_name=self.name,
            position=Position(start=m.start(), end=m.start() + 1),
            matched_text=repr(byte),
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
