"""Report encoding signals and injection co-occurrence."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import re

from petasos.model import (
    Position,
    ScanFinding,
    Severity,
)
from petasos.normalize import _HOMOGLYPH_TABLE, normalize

_BASE64_PATTERN = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
_WORD = re.compile(r"[^\W\d_]+")
# Greek and Cyrillic letters that resemble no Latin letter. A text that uses
# them is written in that script.
_OWN_LETTERS = re.compile(
    "["
    + "".join(
        chr(code)
        for code in range(0x0370, 0x0530)
        if chr(code).isalpha() and code not in _HOMOGLYPH_TABLE
    )
    + "]"
)
_TURKISH = re.compile("[\u00c7\u00e7\u011e\u011f\u0130\u015e\u015f]")
_DOTLESS_I = "\u0131"
# A micro sign and a unit, as in "5 \u03bcs". NFKC writes the sign as Greek mu.
_MICRO_UNIT = re.compile("\u03bc[A-Za-z]{1,3}")


def _hides_latin(original: str) -> bool:
    """Whether look-alike letters stand in for Latin ones.

    True for a word that mixes them with Latin letters, and for a word made only
    of look-alikes in a text with no other sign of being Greek or Cyrillic. Text
    in its own script, a micro unit and a single Greek symbol are ordinary.
    """
    text = normalize(original, map_homoglyphs=False, fold_leet=False).normalized
    own_script = _OWN_LETTERS.search(text) is not None
    turkish = _TURKISH.search(original) is not None
    for found in _WORD.finditer(text):
        word = found.group()
        if word.isascii() or _OWN_LETTERS.search(word) or _MICRO_UNIT.fullmatch(word):
            continue
        swapped = [
            ch for ch in word if ord(ch) in _HOMOGLYPH_TABLE and not (turkish and ch == _DOTLESS_I)
        ]
        if not swapped:
            continue
        if any(ch.isascii() for ch in word):
            return True
        greek_symbol = len(word) == 1 and "\u0370" <= word < "\u0400"
        if not own_script and not greek_symbol:
            return True
    return False


def _check_encoding(
    self: MinimalScanner,
    raw_text: str,
    normalized: object,
    findings: list[ScanFinding],
) -> None:
    from petasos.model import NormalizedText as _NT

    assert isinstance(normalized, _NT)

    invis_rule = "petasos.syntactic.encoding.invisible-chars"
    if invis_rule not in self._suppress_rules and normalized.invisible_chars_stripped > 0:
        findings.append(
            ScanFinding(
                rule_id=invis_rule,
                finding_type="encoding",
                severity=Severity.MEDIUM,
                confidence=1.0,
                message=(f"{normalized.invisible_chars_stripped} invisible character(s) stripped"),
                scanner_name=self.name,
            )
        )

    b64_rule = "petasos.syntactic.encoding.base64-in-text"
    if b64_rule not in self._suppress_rules:
        m = _BASE64_PATTERN.search(raw_text)
        if m:
            findings.append(
                ScanFinding(
                    rule_id=b64_rule,
                    finding_type="encoding",
                    severity=Severity.LOW,
                    confidence=0.7,
                    message="Base64-encoded block detected in text",
                    scanner_name=self.name,
                    position=Position(start=m.start(), end=m.end()),
                    matched_text=m.group()[:50],
                )
            )

    # Homoglyph findings do not require a co-occurring injection.
    homo_rule = "petasos.syntactic.encoding.homoglyph-substitution"
    if (
        homo_rule not in self._suppress_rules
        and "homoglyph_mapped" in normalized.transformations_applied
        and _hides_latin(raw_text)
    ):
        findings.append(
            ScanFinding(
                rule_id=homo_rule,
                finding_type="encoding",
                severity=Severity.LOW,
                confidence=1.0,
                message="Confusable character substitution detected",
                scanner_name=self.name,
            )
        )

    rtl_rule = "petasos.syntactic.encoding.rtl-override"
    if rtl_rule not in self._suppress_rules and normalized.rtl_overrides_detected:
        findings.append(
            ScanFinding(
                rule_id=rtl_rule,
                finding_type="encoding",
                severity=Severity.MEDIUM,
                confidence=1.0,
                message="RTL override character detected",
                scanner_name=self.name,
            )
        )


def _apply_escalation(
    self: MinimalScanner, findings: list[ScanFinding], injection_matched: bool
) -> None:
    if not injection_matched:
        return

    invis_rule = "petasos.syntactic.encoding.invisible-chars"
    for i, f in enumerate(findings):
        if f.rule_id == invis_rule and f.severity == Severity.MEDIUM:
            findings[i] = ScanFinding(
                rule_id=f.rule_id,
                finding_type=f.finding_type,
                severity=Severity.HIGH,
                confidence=f.confidence,
                message=f.message + " (escalated: co-occurs with injection)",
                scanner_name=f.scanner_name,
                position=f.position,
                matched_text=f.matched_text,
            )
