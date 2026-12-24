"""Find credentials in text and keep their values out of every finding.

See docs/architecture/rationale.md, "Credentials in text".
"""

from __future__ import annotations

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
_KEY_RUN = re.compile(r"[A-Za-z0-9+/=]{16,}")
# An Ed25519 key, the shortest in use, has 64 characters.
_KEY_MIN = 60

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
        ):
            found.append(Credential(_TOKEN, "an access token", 0.8, m.start(1), m.end(1)))
    return found


def _private_keys(text: str) -> list[Credential]:
    found = []
    for m in _KEY_HEADER.finditer(text) if "PRIVATE KEY" in text else ():
        end = text.find("-----", m.end())
        if end < 0:
            end = len(text)
        size = 0
        last = m.end()
        # Counting runs reads a body with line numbers or written-out line breaks.
        for run in _KEY_RUN.finditer(text, m.end(), end):
            size += len(run.group())
            last = run.end()
        if size >= _KEY_MIN:
            found.append(Credential(_PRIVATE_KEY, "a private key", 0.95, m.start(), last))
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
    found = [*_tokens(text), *_private_keys(text), *_database_passwords(text)]
    return sorted(found, key=lambda credential: credential.start)


_PIECE = 8


def _shares(text: str | None, pieces: set[str]) -> bool:
    return text is not None and any(
        text[i : i + _PIECE] in pieces for i in range(len(text) - _PIECE + 1)
    )


def _check_credentials(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> None:
    """Report each credential, and take its value out of what other rules quoted."""
    text = normalized.normalized
    credentials = find_credentials(text)
    if not credentials:
        return
    pieces = {
        text[i : i + _PIECE] for c in credentials for i in range(c.start, c.end - _PIECE + 1)
    }
    for index, finding in enumerate(findings):
        if _shares(finding.matched_text, pieces):
            finding = replace(finding, matched_text=None)
        if _shares(finding.message, pieces):
            finding = replace(finding, message="Matched text holds a credential and is not shown")
        findings[index] = finding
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
