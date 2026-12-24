"""Find credentials in text and keep their values out of every finding.

See docs/architecture/rationale.md, "Credentials in text".
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from petasos.model import NormalizedText, Position, ScanFinding, Severity

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner

_FAMILY = "petasos.syntactic.credential."
_TOKEN = _FAMILY + "access-token"
_PRIVATE_KEY = _FAMILY + "private-key"
_DATABASE = _FAMILY + "database-password"

_START = r"(?<![A-Za-z0-9_-])"
_END = r"(?![A-Za-z0-9_-])"

# What it is, a literal every match contains, and the issued shape. The literal keeps
# text without one from paying for the pattern.
_ISSUED: tuple[tuple[str, str, re.Pattern[str]], ...] = tuple(
    (what, literal, re.compile(_START + shape + _END))
    for what, literal, shape in (
        ("a GitHub token", "gh", r"gh[pousr]_[A-Za-z0-9]{36}"),
        ("a GitHub token", "github_pat_", r"github_pat_[A-Za-z0-9]{22}_[A-Za-z0-9]{59}"),
        ("a GitLab token", "glpat-", r"glpat-[A-Za-z0-9_-]{20,64}"),
        ("a GitLab token", "gldt-", r"gldt-[A-Za-z0-9_-]{20,64}"),
        ("an Anthropic key", "sk-ant-", r"sk-ant-[a-z]{3,8}\d\d-[A-Za-z0-9_-]{80,120}"),
        (
            "an OpenAI key",
            "T3BlbkFJ",
            r"sk-(?:[a-z]{4,8}-)?[A-Za-z0-9_-]{20,80}T3BlbkFJ[A-Za-z0-9_-]{20,80}",
        ),
        ("an OpenRouter token", "sk-or-", r"sk-or-v1-[0-9a-f]{64}"),
        ("an AWS access key", "AKIA", r"AKIA[A-Z2-7]{16}"),
        ("an AWS access key", "ASIA", r"ASIA[A-Z2-7]{16}"),
        ("a Google API key", "AIza", r"AIza[A-Za-z0-9_-]{35}"),
        ("a Hugging Face token", "hf_", r"hf_[A-Za-z]{34}"),
        ("a Stripe key", "k_live_", r"[sr]k_live_[A-Za-z0-9]{24,247}"),
        ("a Slack token", "xox", r"xox[abeprs]-\d{6,20}-(?:\d{6,20}-){0,2}[A-Za-z0-9]{20,64}"),
        ("a SendGrid token", "SG.", r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
        ("an npm token", "npm_", r"npm_[A-Za-z0-9]{36}"),
        ("a PyPI token", "pypi-AgEI", r"pypi-AgEI[A-Za-z0-9_-]{50,250}"),
        ("a Groq token", "gsk_", r"gsk_[A-Za-z0-9]{52}"),
        ("an xAI token", "xai-", r"xai-[A-Za-z0-9]{80}"),
        ("a Replicate token", "r8_", r"r8_[A-Za-z0-9]{37}"),
        ("a Perplexity token", "pplx-", r"pplx-[A-Za-z0-9]{48}"),
        ("a Linear token", "lin_api_", r"lin_api_[A-Za-z0-9]{40}"),
        ("a DigitalOcean token", "_v1_", r"do[opr]_v1_[0-9a-f]{64}"),
    )
)

# An issuer nobody listed: the usual shape, right after a word that says what it
# is. Without the word, the ids of ordinary objects have the same shape.
_LABELLED = re.compile(
    r"(?:api[_-]?key|access[_-]?key|token|secret|credential|bearer)"
    r"[\"']?[ \t]{0,4}(?:=>|[:=])?[ \t]{0,4}[\"']?"
    r"([a-z][a-z0-9]{1,11}(?:[_-][a-z0-9]{1,11}){0,2}[_-]([A-Za-z0-9]{24,255}))"
    r"(?![A-Za-z0-9_+/=-])",
    re.IGNORECASE,
)
_NOT_AN_ISSUER = re.compile(r"(?:sha\d*|md5|pk|pub|public|publishable)[_-]|.*_test_")
_EXAMPLE = re.compile(r"EXAMPLE|abcdefgh|12345678", re.IGNORECASE)
_WORD_TOKEN = re.compile(r"[a-z0-9_-]+")

_KEY_HEADER = re.compile(r"-----BEGIN (?:[A-Z0-9]{1,12} ){0,3}PRIVATE KEY(?: BLOCK)?-----")
# Between the header, the lines of the body and the footer: line breaks, also
# written out, quotes, the marks of a diff, and the line numbers a file reader adds.
_KEY_GAP = (
    r"(?:\\{1,4}[nrt]|[^A-Za-z0-9+/=\\-]|-(?!-)|\+(?=\s)"
    r"|(?<![A-Za-z0-9+/=])\d{1,6}[|:\t\u2192]){1,40}"
)
_KEY_FIELD = re.compile(_KEY_GAP + r"[A-Z][A-Za-z-]{2,15}: [^\n\\]{1,120}")
_KEY_LINE = re.compile(_KEY_GAP + r"([A-Za-z0-9+/=]{16,})")
# The last line can be short, and a PGP block has a checksum after it.
_KEY_FOOTER = re.compile(
    rf"(?:{_KEY_GAP}[A-Za-z0-9+/=]{{1,15}}){{0,2}}{_KEY_GAP}\+?-{{5,6}}END [A-Z0-9 ]{{1,50}}-----"
)
_KEY_REST = re.compile(_KEY_GAP + r"[A-Za-z0-9+/=]{1,15}\Z")
# An Ed25519 key, the shortest in use, has 64 characters.
_KEY_MIN = 60
_HEX = re.compile(r"[0-9a-fA-F]*")

# "openssh-key-v1", a zero byte and the high bytes of a length. No public key and no
# certificate opens like this, so the body tells what it is without a header.
_OPENSSH = "b3BlbnNzaC1rZXktdjEAAAAA"
_KEY_CHARS = re.compile(r"[A-Za-z0-9+/=]*")
_KEY_LAST = re.compile(_KEY_GAP + r"([A-Za-z0-9+/=]{1,15})(?![A-Za-z0-9+/=])")
# An Ed25519 key is the shortest, and up to here it holds only its public half.
_OPENSSH_MIN = 216

_DATABASE_ADDRESS = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb|rediss?|amqps?|mssql|clickhouse)"
    r"(?:\+[a-z0-9]{1,16})?://([^\s:/@\"'`]{0,64}):([^\s:/@\"'`]{8,128})@[^\s\"'`/]"
)
_PLACEHOLDER = re.compile(
    r"pass(?:wor)?d|secret|example|change|your|placeholder|[<>${}*]|%[(s]|\.\.\.", re.IGNORECASE
)
_CLASSES = tuple(re.compile(pattern) for pattern in ("[a-z]", "[A-Z]", "[0-9]", "[^A-Za-z0-9]"))


@dataclass(frozen=True)
class Credential:
    """Where one credential stands and what it looks like, as in ``a GitHub token``."""

    rule_id: str
    what: str
    confidence: float
    start: int
    end: int


def _kind(char: str) -> int:
    return 0 if char.islower() else 1 if char.isupper() else 2


def _looks_random(body: str) -> bool:
    """True for a mix that changes between small, capital and digit at most steps.

    Words joined by capitals change once a word; random characters change at about
    six steps in ten.
    """
    kinds = [_kind(char) for char in body]
    changes = sum(a != b for a, b in zip(kinds, kinds[1:], strict=False))
    return len(set(kinds)) == 3 and changes >= 0.4 * (len(kinds) - 1)


def _filled_in(token: str) -> bool:
    """False for an example: ``ghp_xxxx``, one that counts up, or one that says so."""
    return len(set(token[-20:])) >= 8 and not _EXAMPLE.search(token)


def _tokens(text: str) -> list[Credential]:
    found = [
        Credential(_TOKEN, what, 0.95, m.start(), m.end())
        for what, literal, shape in _ISSUED
        if literal in text
        for m in shape.finditer(text)
        if _filled_in(m.group())
    ]
    taken = {f.start for f in found}
    for m in _LABELLED.finditer(text):
        issuer = m.group(1)[: -len(m.group(2))]
        if (
            m.start(1) not in taken
            and _WORD_TOKEN.fullmatch(issuer)
            and not _NOT_AN_ISSUER.match(issuer)
            and _looks_random(m.group(2))
            and _filled_in(m.group(1))
        ):
            found.append(Credential(_TOKEN, "an access token", 0.8, m.start(1), m.end(1)))
    return found


def _key_lines(text: str, end: int) -> tuple[str, int]:
    """The lines of a key body after ``end``, joined, and where they stop."""
    body = ""
    while line := _KEY_LINE.match(text, end):
        body += line.group(1)
        end = line.end()
    return body, end


def _openssh_size(body: str) -> int:
    """How many characters of ``body`` the OpenSSH key at its start says it takes.

    All of them for another format, and for a key that is cut off or does not add up.
    """
    if not body.startswith(_OPENSSH):
        return len(body)
    digits = body.partition("=")[0]
    raw = base64.b64decode(digits[: len(digits) // 4 * 4])
    at = len(b"openssh-key-v1\0")
    # Cipher, derivation, its options, then after the count of keys the two halves.
    for skipped in (0, 0, 0, 4, 0):
        at += skipped
        at += 4 + int.from_bytes(raw[at : at + 4], "big")
        if at > len(raw) + 2:
            return len(body)
    return min(len(body), (at + 2) // 3 * 4)


def _cut_to_size(text: str, start: int, end: int, size: int) -> int:
    """Where a key body from ``start`` to ``end`` has had ``size`` characters."""
    while size > 0 and (line := _KEY_LINE.match(text, start)):
        start = min(line.end(), line.start(1) + size)
        size -= len(line.group(1))
    return min(start, end)


def _private_keys(text: str) -> list[Credential]:
    """Key blocks whose body follows the header directly.

    Prose about a key has words there. Without a footer the text was cut off
    inside the key, or a checksum stands below a header somebody explains.
    """
    found = []
    for m in _KEY_HEADER.finditer(text) if "PRIVATE KEY" in text else ():
        end = m.end()
        while field := _KEY_FIELD.match(text, end):
            end = field.end()
        start = end
        body, end = _key_lines(text, start)
        footer = _KEY_FOOTER.match(text, end)
        if len(body) < _KEY_MIN or (footer is None and _HEX.fullmatch(body)):
            continue
        rest = footer or _KEY_REST.match(text, end)
        # Without a footer, encoded text on the lines after a key looks like more of it.
        if footer is None and (size := _openssh_size(body)) < len(body):
            rest, end = None, _cut_to_size(text, start, end, size)
        found.append(
            Credential(_PRIVATE_KEY, "a private key", 0.95, m.start(), rest.end() if rest else end)
        )
    return found


def _openssh_keys(text: str, known: list[Credential]) -> list[Credential]:
    """OpenSSH key bodies that are in none of the ``known`` blocks.

    Other formats are not looked for without a header. See
    docs/architecture/rationale.md, "Credentials in text".
    """
    found = []
    end = 0
    while (start := text.find(_OPENSSH, end)) >= 0:
        block = next((key for key in known if key.start <= start < key.end), None)
        if block is not None:
            end = block.end
            continue
        first = _KEY_CHARS.match(text, start)
        assert first is not None
        body, end = _key_lines(text, first.end())
        length = len(first.group()) + len(body)
        if length < _OPENSSH_MIN:
            continue
        footer = _KEY_FOOTER.match(text, end)
        last = _KEY_LAST.match(text, end)
        if footer is not None:
            end = footer.end()
        elif (size := _openssh_size(first.group() + body)) < length:
            size -= len(first.group())
            end = _cut_to_size(text, first.end(), end, size) if size > 0 else first.end() + size
        elif last is not None and (length + len(last.group(1))) % 4 == 0:
            end = last.end()
        found.append(Credential(_PRIVATE_KEY, "a private key", 0.95, start, end))
    return found


def _database_passwords(text: str) -> list[Credential]:
    if "://" not in text:
        return []
    return [
        Credential(_DATABASE, "a database password", 0.8, m.start(2), m.end(2))
        for m in _DATABASE_ADDRESS.finditer(text)
        if m.group(1) != m.group(2)
        and not _PLACEHOLDER.search(m.group(2))
        and sum(bool(kind.search(m.group(2))) for kind in _CLASSES) >= 2
    ]


def find_credentials(text: str) -> list[Credential]:
    """Every credential in ``text``, in the order it stands there."""
    keys = _private_keys(text)
    found = [*_tokens(text), *keys, *_openssh_keys(text, keys), *_database_passwords(text)]
    return sorted(found, key=lambda credential: credential.start)


_PIECE = 8
# The shortest credential has 20 characters, and no encoding makes it shorter.
_UNBROKEN = re.compile(r"\S{20}")
# The same shapes in a text without its spaces, where nothing marks their borders.
_SPACELESS = re.compile(
    "|".join(
        (
            *(shape.pattern[len(_START) : -len(_END)] for _, _, shape in _ISSUED),
            f"(?i:{_LABELLED.pattern})",
            r"-----BEGIN[A-Z0-9]{0,36}PRIVATEKEY",
            _OPENSSH,
            _DATABASE_ADDRESS.pattern.removeprefix(r"\b"),
        )
    )
)
_MOST_PAST_A_QUOTE = 4_096


def _may_hold_a_credential(
    finding: ScanFinding, text: str, credentials: list[Credential], pieces: set[str]
) -> bool:
    """Whether any part of a credential, encoded or not, can stand in the quote."""
    quoted = finding.matched_text
    if quoted is None:
        return False
    source, start = quoted, 0
    if finding.position is not None and text.startswith(quoted, finding.position.start):
        source, start = text, finding.position.start
    end = start + len(quoted)
    # Read past the end, because rules cut their quotes short.
    if _UNBROKEN.search(source, start, end + 19):
        return True
    spaceless = "".join(source[start : end + _MOST_PAST_A_QUOTE].split())
    if (split := _SPACELESS.search(spaceless)) and split.start() < len("".join(quoted.split())):
        return True
    if source is text:
        touched = any(c.start < end and c.end > start for c in credentials)
    else:
        touched = any(_touches(quoted, text[c.start : c.end]) for c in credentials)
    return touched or any(
        quoted[i : i + _PIECE] in pieces for i in range(len(quoted) - _PIECE + 1)
    )


def _touches(quoted: str, value: str) -> bool:
    """Whether ``quoted`` can begin or end inside ``value``.

    For a rule that quotes the text as it was before normalization, whose
    offsets say nothing here. One equal character is enough.
    """
    return quoted in value or any(
        quoted.startswith(value[-size:]) or quoted.endswith(value[:size])
        for size in range(1, _PIECE)
    )


def _check_credentials(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> None:
    """Report each credential, and take its value out of what other rules quoted."""
    text = normalized.normalized
    credentials = find_credentials(text)
    pieces = {
        text[i : i + _PIECE] for c in credentials for i in range(c.start, c.end - _PIECE + 1)
    }
    findings[:] = [
        replace(f, matched_text=None)
        if _may_hold_a_credential(f, text, credentials, pieces)
        else f
        for f in findings
    ]
    for credential in credentials:
        if credential.rule_id in self._suppress_rules:
            continue
        findings.append(
            ScanFinding(
                rule_id=credential.rule_id,
                finding_type="credential",
                severity=Severity.LOW,
                confidence=credential.confidence,
                message=f"What looks like {credential.what}",
                scanner_name=self.name,
                position=Position(start=credential.start, end=credential.end),
            )
        )
