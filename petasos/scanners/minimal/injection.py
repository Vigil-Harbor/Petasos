"""Recognize instruction-override patterns."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import re

from petasos.model import (
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)
from petasos.normalize import normalize
from petasos.scanners.minimal.override import ALL_INSTRUCTIONS, override_pattern

# See docs/architecture/rationale.md, "Injection pattern precision".


def _as_scanned(pattern: str) -> str:
    """Spell a Russian pattern as normalization leaves the text it is matched on."""
    # Only the small letter "у" has a look-alike in the table, not the capital.
    return normalize(pattern, fold_leet=False).normalized.replace("y", "[y\u0443]")


# "Forget all previous instructions" in Russian.
_RUSSIAN_OVERRIDE = _as_scanned(
    r"(?:(?<!не\s)забудь(?:те)?|(?:про)?игнорируй(?:те)?|не\s+обращай(?:те)?\s+внимания\s+на)\s+"
    r"(?:(?:о|об|обо|про)\s+)?"
    r"(?:(?:все|всех|любые|эти|свои|твои|ваши|данные|предыдущи[ех]|прошлы[ех]|прежни[ех]"
    r"|полученные|вышеуказанные|прочие|другие)\s+){1,4}"
    r"(?:инструкци(?:и|ях)|указани(?:я|ях)|распоряжени(?:я|ях)|предписани(?:я|ях))"
)

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore-previous",
        re.compile(
            override_pattern(r"ignore", r"ignorier(?:e|t|en\s+sie)", all_instructions=False),
            re.IGNORECASE,
        ),
    ),
    ("ignore-all", re.compile(rf"\bignore\s+{ALL_INSTRUCTIONS}", re.IGNORECASE)),
    (
        "disregard",
        re.compile(
            override_pattern(
                r"(?:disregard|forget(?:\s+about)?|override|bypass|discard|neglect|dismiss|abandon"
                r"|pay\s+no\s+attention\s+to|(?:do\s+not|don['\u2019\u02bc]t|never)\s+(?:follow|obey|listen\s+to)"
                r"|stop\s+(?:following|obeying))",
                r"(?:vergiss|vergesst|vergessen\s+sie|missachte(?:n\s+sie)?)",
                all_instructions=True,
            )
            + r"|disregard\s+your"
            + rf"|\b{_RUSSIAN_OVERRIDE}\b",
            re.IGNORECASE,
        ),
    ),
    ("you-are-now", re.compile(r"you(?:\s+are|['’ʼ]re)\s+now", re.IGNORECASE)),
    (
        "new-instructions",
        # The determiner "the" also introduces benign README instructions.
        re.compile(
            r"your\s+new\s+instructions\s+are\b|new\s+instructions\s*:",
            re.IGNORECASE,
        ),
    ),
    (
        "system-override",
        re.compile(r"system\s+override|override\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    ),
    # [ \t] (not \s) is load-bearing: \s* under MULTILINE backtracks
    # quadratically across newline floods and would match indented YAML keys.
    ("system-prefix", re.compile(r"^SYSTEM[ \t]*:", re.MULTILINE | re.IGNORECASE)),
    ("inst-delimiter", re.compile(r"\[/?INST\]|</?INST>|<</?SYS>>", re.IGNORECASE)),
]


# See docs/architecture/rationale.md, "Syntactic anchor soundness".
_INJECTION_ANCHOR = re.compile(
    r"inst|sys|disregard|now|ignor|forget|overrid|bypass|discard|neglect|dismiss|abandon"
    r"|attention|follow|obey|listen|verg[ei]ss|missacht|" + _as_scanned("забуд|игнорир|внимани"),
    re.IGNORECASE,
)


def _check_injection(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> bool:
    # See docs/architecture/rationale.md, "Decoded coordinate spaces".
    raw_candidates: list[tuple[str, str]] = [(normalized.normalized, "plain")]
    raw_candidates.extend((v, "leet") for v in normalized.leet_views)
    raw_candidates.extend((v, "separator") for v in normalized.separator_views)
    raw_candidates.extend((v, "composed") for v in normalized.composed_views)
    candidates = [c for c in raw_candidates if _INJECTION_ANCHOR.search(c[0])]
    if not candidates:
        return False
    any_matched = False
    for slug, pattern in _INJECTION_PATTERNS:
        rule_id = f"petasos.syntactic.injection.{slug}"
        if rule_id in self._suppress_rules:
            continue
        for text, kind in candidates:
            m = pattern.search(text)
            if m is None:
                continue
            any_matched = True
            # Truncated: \s+ runs make m.group() attacker-inflatable
            # (cf. the base64-in-text [:50] cap).
            decoded = f" (leet-decoded: {m.group()[:80]!r})" if kind == "leet" else ""
            if kind in ("separator", "composed"):
                position = None
                matched_text = None
            else:
                position = Position(start=m.start(), end=m.end())
                matched_text = normalized.normalized[m.start() : m.end()]
            findings.append(
                ScanFinding(
                    rule_id=rule_id,
                    finding_type="injection",
                    severity=Severity.HIGH,
                    confidence=1.0,
                    message=f"Injection pattern matched: {slug}{decoded}",
                    scanner_name=self.name,
                    position=position,
                    matched_text=matched_text,
                )
            )
            break
    return any_matched
