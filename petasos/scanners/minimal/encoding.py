"""Report encoding signals and injection co-occurrence."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import base64
import re
import unicodedata

from petasos.model import (
    Position,
    ScanFinding,
    Severity,
)
from petasos.normalize import _HOMOGLYPH_TABLE, _is_strippable, normalize
from petasos.scanners.minimal.credentials import find_credentials

_BASE64_PATTERN = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
_MOST_OF_A_RUN = 8_192
_MOST_DECODED = 131_072
_HEX_RUN = re.compile(r"(?:[0-9A-Fa-f]{2}){20,}")
# Readable text in decoded bytes: ASCII, UTF-8 for other alphabets, and the UTF-16
# that PowerShell takes. Chance does not make a run this long.
_READABLE = re.compile(
    rb"(?<![\t\n\r\x20-\x7e])[\t\n\r\x20-\x7e]{24}"
    rb"|(?:[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[ ,.]){10}"
    rb"|(?:[\x20-\x7e]\x00){12}"
)
# Shorter than that, but as long as the shortest credential.
_SHORT = re.compile(rb"[\t\n\r\x20-\x7e]{16,}")
_LATIN = re.compile("[A-Za-z]")
_WORD = re.compile(r"[^\W_]+")
_MARKS = re.compile(
    "[\u0300-\u036f\u0483-\u0487\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20f0\ufe00-\ufe0f\ufe20-\ufe2f]"
)
_SENTENCE_END = re.compile(r"[.!?\u2026]+(?=\s)|\n")
_LOOK_ALIKE = re.compile("[" + "".join(map(chr, _HOMOGLYPH_TABLE)) + "]")
# Cyrillic and Greek letters that resemble no Latin letter: a word with one is
# written in that script.
_OWN = re.compile(
    "[\u0431\u0432\u0433\u0434\u0436\u0437\u0438\u043b\u043f\u0444\u0446-\u044f\u0452\u0454\u0459-\u045b\u045f\u0491"
    "\u0411\u0413\u0414\u0416-\u0418\u041b\u041f\u0424\u0426-\u042f\u0402\u0404\u0409-\u040b\u040f\u0490"
    "\u03b2-\u03b4\u03b6\u03b8\u03bb\u03be\u03c0\u03c2\u03c3\u03c6-\u03c9"
    "\u0393\u0394\u0398\u039b\u039e\u03a0\u03a3\u03a6-\u03a9]"
)
# Cyrillic letters that do resemble Latin ones and that normalization leaves alone.
_UNMAPPED = re.compile("[\u04c0\u04cf\u0501\u051b\u051d\u04bb]")
_GREEK_SYMBOL = re.compile("[0-9]*[\u03b1\u03b5\u03b7\u03b9\u03ba\u03bc\u03bd\u03c1\u03c4][0-9]*")
# "5 \u03bcs". NFKC writes the micro sign as Greek mu.
_MICRO_UNIT = re.compile("[0-9]*\u03bc(?:s|sec|m|M|g|l|L|A|V|W|F|H|N|T|K|C|J|Hz|Pa|Sv|mol|rad)")
_TURKISH = re.compile("[\u00c7\u00e7\u011e\u011f\u0130\u015e\u015f]")
# A Russian ending on a Latin name: "README-\u0430".
_ENDING = re.compile("(?:\u0430|\u0443|\u0435|\u043e\u043c|\u0430\u0445|\u0430\u043c)")
_LATIN_BEFORE = re.compile(r"[A-Za-z][0-9]*[._@/:\[\]-]+$")
_LATIN_AFTER = re.compile(r"[._@/:\[\]-]+[0-9]*[A-Za-z]")
_HOST = re.compile(r"(?:://|@)([^/\s?#]*)")
_ADDRESS = re.compile(r"://|@|\w\.[A-Za-z]{2}")
_JOINT = 24


def _hides_latin(text: str) -> bool:
    """Whether look-alike letters stand in for Latin ones.

    Judged word by word. A word that mixes them with Latin letters is a
    substitution, and so is one made of look-alikes and joined to a Latin word, as
    in an address, whatever the language around it. A word made of look-alikes
    that stands alone is read in the script of its own sentence.
    """
    text = unicodedata.normalize("NFKC", text)
    if _LATIN.search(text) is None:
        text = _fold(text)
        if _UNMAPPED.search(text) is None and _OWN.search(text) is not None:
            return False
    own_text: bool | None = None
    for sentence in _SENTENCE_END.split(text):
        folded = _fold(sentence)
        if _LOOK_ALIKE.search(folded) is None:
            continue
        found = _sentence_hides_latin(folded, _TURKISH.search(sentence) is not None)
        if found is None:
            if own_text is None:
                own_text = _OWN.search(_fold(text)) is not None
            found = not own_text
        if found:
            return True
    return False


def _fold(text: str) -> str:
    """The text without accents, as the look-alike table sees it."""
    if text.isascii():
        return text
    return unicodedata.normalize("NFC", _MARKS.sub("", unicodedata.normalize("NFD", text)))


def _sentence_hides_latin(sentence: str, turkish: bool) -> bool | None:
    """The verdict for one sentence, or None when only the rest of the text can tell."""
    latin = own = 0
    alone = False
    for token in sentence.split():
        has_latin = _LATIN.search(token) is not None
        latin += has_latin
        if token.isascii():
            continue
        own += _OWN.search(token) is not None
        if _LOOK_ALIKE.search(token) is None:
            continue
        address = _ADDRESS.search(token) is not None
        if has_latin:
            for host in _HOST.findall(token):
                if _LATIN.search(host) and _LOOK_ALIKE.search(host):
                    return True
        for found in _WORD.finditer(token):
            word = found.group()
            letters = _LOOK_ALIKE.findall(word)
            if not letters:
                continue
            if _LATIN.search(word):
                dotless_i = turkish and not address and set(letters) == {"\u0131"}
                if dotless_i or _MICRO_UNIT.fullmatch(word):
                    continue
                return True
            if _OWN.search(word):
                continue
            if _UNMAPPED.search(word):
                return True
            if has_latin:
                start, end = found.span()
                before = _LATIN_BEFORE.search(token[max(0, start - _JOINT) : start])
                after = _LATIN_AFTER.match(token, end)
                ending = after is None and token[start - 1] == "-" and _ENDING.fullmatch(word)
                symbol = not address and _GREEK_SYMBOL.fullmatch(word)
                if (before or after) and not ending and not symbol:
                    return True
            if _GREEK_SYMBOL.fullmatch(word) is None:
                alone = True
    if not alone:
        return False
    if own == latin == 0:
        return None
    return own <= latin


def _encodes_text(self: MinimalScanner, run: str) -> bool:
    """Whether a run of letters, digits, "+" and "/" decodes to readable text.

    A long path, a checksum and a signature have the same alphabet and do not. Up
    to three characters of something else may stand before the encoding. Text too
    short to be sure of counts when another rule finds something in it.
    """
    run = run.rstrip("=")
    decoded = [bytes.fromhex(m.group()) for m in _HEX_RUN.finditer(run)]
    for at in range(min(4, len(run))):
        part = run[at:]
        part = part[: len(part) - (len(part) % 4 == 1)]
        decoded.append(base64.b64decode(part + "=" * (-len(part) % 4)))
    return any(_READABLE.search(raw) for raw in decoded) or any(
        _says_something(self, short.group().decode("ascii"))
        for raw in decoded
        for short in _SHORT.finditer(raw)
    )


def _says_something(self: MinimalScanner, text: str) -> bool:
    """Whether a credential or an injection rule finds something in ``text``."""
    if find_credentials(text):
        return True
    findings: list[ScanFinding] = []
    self._check_injection(normalize(text), findings)
    return bool(findings)


def _encoded_text(self: MinimalScanner, text: str) -> re.Match[str] | None:
    """The first run that encodes text, or that is too long to be sure it does not.

    The body of a private key is reported as the key. Its comment is readable text
    too, and is no second finding.
    """
    read = 0
    claimed: list[tuple[int, int]] | None = None
    for run in _BASE64_PATTERN.finditer(text):
        length = len(run.group())
        read += length
        if length > _MOST_OF_A_RUN or read > _MOST_DECODED:
            return run
        if not _encodes_text(self, run.group()):
            continue
        if claimed is None:
            claimed = [
                (c.start, c.end)
                for c in find_credentials(text)
                if c.rule_id not in self._suppress_rules
            ]
        if not any(start <= run.start() and run.end() <= end for start, end in claimed):
            return run
    return None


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
        m = _encoded_text(self, raw_text)
        if m:
            findings.append(
                ScanFinding(
                    rule_id=b64_rule,
                    finding_type="encoding",
                    severity=Severity.LOW,
                    confidence=0.7,
                    message="Base64-encoded block detected in text",
                    scanner_name=self.name,
                    # No quote: whoever reads it could decode a key from it.
                    position=Position(start=m.start(), end=m.end()),
                )
            )

    # Homoglyph findings do not require a co-occurring injection.
    homo_rule = "petasos.syntactic.encoding.homoglyph-substitution"
    if (
        homo_rule not in self._suppress_rules
        and "homoglyph_mapped" in normalized.transformations_applied
        and _hides_latin(
            "".join(ch for ch in raw_text if not _is_strippable(ch))
            if normalized.invisible_chars_stripped
            else raw_text
        )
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
