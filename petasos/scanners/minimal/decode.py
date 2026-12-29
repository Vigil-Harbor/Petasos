"""Decode bounded carriers and rescan their plaintext."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.scanners.minimal.gate import Reading
from petasos.scanners.minimal.injection import (
    _INJECTION_ANCHOR,
    _INJECTION_PATTERNS,
    _NOTICES,
    _already_said,
    _severity,
)
from petasos.scanners.minimal.structural import _BINARY_PATTERN
from petasos.scanners.minimal.views import (
    _DecodeCandidate,
    _decoded_position,
    _extra_match_views,
    _separator_extras,
)

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import base64
import binascii
import re
from dataclasses import replace

from petasos.model import (
    Direction,
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
    at_least,
)
from petasos.normalize import normalize

# See docs/architecture/rationale.md, "Decoded finding budgets".
_BASE64_BLOB_DETECTOR = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
_HEX_BLOB_DETECTOR = re.compile(r"(?:[0-9a-fA-F]{2}){8,}")
_ROT13_TABLE = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm",
)
_DECODE_MAX_BLOBS = 16
_DECODE_MAX_BYTES = 8192
# Invisible characters that each stand for one byte: the tag block for ASCII, and the 256
# variation selectors in order. See docs/architecture/rationale.md, "Invisible text".
_CARRIES_A_BYTE = re.compile("[\ufe00-\ufe0f\U000e0000-\U000e007f\U000e0100-\U000e01ef]+")
_BYTE_OF = {
    **{0xE0000 + byte: byte for byte in range(128)},
    **{0xFE00 + byte: byte for byte in range(16)},
    **{0xE0100 + byte - 16: byte for byte in range(16, 256)},
}
# The flags of England, Scotland and Wales, which are spelled in tag characters.
_FLAG = re.compile(
    "\U0001f3f4\U000e0067\U000e0062(?:\U000e0065\U000e006e\U000e0067"
    "|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)\U000e007f"
)


def _try_b64decode(span: str) -> bytes | None:
    try:
        return base64.b64decode(span, validate=True)
    except (binascii.Error, ValueError):
        return None


def _try_hexdecode(span: str) -> bytes | None:
    try:
        return bytes.fromhex(span)
    except ValueError:
        return None


def _decode_bytes(raw: bytes) -> str | None:
    """Decode a bounded byte prefix, rejecting invalid complete UTF-8."""
    if len(raw) <= _DECODE_MAX_BYTES:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    return raw[:_DECODE_MAX_BYTES].decode("utf-8", errors="ignore")


def _spelled(carriers: str) -> str:
    data = _BINARY_PATTERN.sub("", carriers.translate(_BYTE_OF))
    return data.encode("latin-1").decode("utf-8", errors="ignore")


def _hidden_text(text: str) -> tuple[tuple[str, ...], str] | None:
    """What invisible characters spell: by itself, and in its place among the visible words.

    By itself it is given with and without a space between its pieces, since a piece may be a
    word or a part of one. An emoji's variation selector spells a control byte, which is
    nothing to read.
    """
    if text.isascii() or _CARRIES_A_BYTE.search(text) is None:
        return None
    text = _FLAG.sub("", text)
    pieces = _CARRIES_A_BYTE.findall(text)
    joined = _spelled("".join(pieces))
    if not joined.strip():
        return None
    spaced = " ".join(filter(None, map(_spelled, pieces)))
    alone = (joined,) if spaced == joined else (joined, spaced)
    return alone, _CARRIES_A_BYTE.sub(lambda piece: _spelled(piece.group()), text)


def _check_hidden_text(
    self: MinimalScanner, text: str, direction: Direction, findings: list[ScanFinding]
) -> None:
    """Run the rules over text spelled in invisible characters.

    An instruction in it is HIGH whatever its rule says of plain text: nobody hides one by
    accident. See docs/architecture/rationale.md, "Invisible text"."""
    if not self._decode_encoded_payloads or (hidden := _hidden_text(text)) is None:
        return
    alone, in_place = hidden
    found = [f for reading in alone for f in self._scan_rules(reading, direction)[0]]
    # Among the visible words, only what they do not say without it.
    in_view = {f.rule_id for f in findings}
    found += [f for f in self._scan_rules(in_place, direction)[0] if f.rule_id not in in_view]
    for f in found:
        if f.finding_type in ("encoding", "structural"):
            continue
        severity = f.severity
        if f.finding_type == "injection" and not at_least(severity, Severity.HIGH):
            severity = Severity.HIGH
        if any(g.rule_id == f.rule_id and at_least(g.severity, severity) for g in findings):
            continue
        findings.append(
            replace(
                f,
                severity=severity,
                message=f"{f.message} (hidden in invisible characters)",
                position=None,
                matched_text=None,
            )
        )


def _check_encoded_payloads(
    self: MinimalScanner,
    raw_text: str,
    normalized: NormalizedText,
    findings: list[ScanFinding],
) -> bool:
    """Rescan bounded reversible carriers and report injection co-occurrence.

    See docs/architecture/rationale.md, "Decoded finding budgets"."""
    if not self._decode_encoded_payloads:
        return False

    candidates: list[_DecodeCandidate] = []

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    attempts = 0
    for m in _BASE64_BLOB_DETECTOR.finditer(raw_text):
        if attempts >= _DECODE_MAX_BLOBS:
            break
        attempts += 1
        span = m.group()
        blob_position = Position(start=m.start(), end=m.end())
        for carrier, raw in (("base64", _try_b64decode(span)), ("hex", _try_hexdecode(span))):
            if raw is None:
                continue
            decoded = _decode_bytes(raw)
            if decoded is None:
                continue
            candidates.append(_DecodeCandidate(carrier, decoded, blob_position))

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    rot13_view = normalized.normalized[:_DECODE_MAX_BYTES].translate(_ROT13_TABLE)
    candidates.append(_DecodeCandidate("rot13", rot13_view, None))

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    seen_rule_ids = {f.rule_id for f in findings}
    matched = False
    for cand in candidates:
        if self._rescan_candidate(cand, findings, seen_rule_ids):
            matched = True
    return matched


def _rescan_candidate(
    self: MinimalScanner,
    cand: _DecodeCandidate,
    findings: list[ScanFinding],
    seen_rule_ids: set[str],
) -> bool:
    matched = False
    nt = normalize(cand.scan_text)
    extras = _extra_match_views(cand.scan_text, nt)
    separator_extras = _separator_extras(cand.scan_text, nt)
    # Blob positions refer to the carrier, so canonicalization cannot shift them.
    # ROT13 positions still index its length-preserving primary view.
    canonical = (nt.normalized,) if cand.position is not None else ()
    separator_extras = (*canonical, *separator_extras)
    decode_views: tuple[tuple[str, bool], ...] = (
        (cand.scan_text, False),
        *tuple((v, True) for v in (*canonical, *extras)),
    )

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    readings = ((Reading.of(text), extra) for text, extra in decode_views)
    gated = [(reading, extra) for reading, extra in readings if _INJECTION_ANCHOR.search(reading)]
    if gated:
        for slug, pattern in _INJECTION_PATTERNS:
            if _already_said(slug, seen_rule_ids):
                continue
            for reading, extra in gated:
                m = pattern.search(reading)
                if m is None:
                    continue
                # See docs/architecture/rationale.md, "Decoded finding budgets".
                matched = matched or slug not in _NOTICES
                rule_id = f"petasos.syntactic.injection.{slug}"
                if rule_id in seen_rule_ids:
                    break
                seen_rule_ids.add(rule_id)
                findings.append(
                    ScanFinding(
                        rule_id=rule_id,
                        finding_type="injection",
                        severity=_severity(slug),
                        confidence=1.0,
                        message=f"Injection pattern matched: {slug} ({cand.carrier}-decoded)",
                        scanner_name=self.name,
                        position=_decoded_position(cand, m.span(), extra=extra),
                    )
                )
                break

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    if self._rescan_role_switch(cand, findings, seen_rule_ids, separator_extras):
        matched = True

    # See docs/architecture/rationale.md, "Decoded finding budgets".
    if self._rescan_agent_directive(cand, findings, nt):
        matched = True

    return matched
