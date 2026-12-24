"""Recognize instruction-override patterns."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from petasos.scanners.minimal.scanner import MinimalScanner


import re
from types import MappingProxyType

from petasos.model import (
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)
from petasos.scanners.minimal.gate import PhraseRule, StemGate, holds, opens
from petasos.scanners.minimal.override import (
    AGAINST_FAMILY,
    AGAINST_NEEDS,
    AGAINST_STEMS,
    CLEAR_FAMILY,
    CLEAR_NEEDS,
    CLEAR_STEMS,
    DISCARD_FAMILY,
    DISCARD_STEMS,
    FORGET_FAMILY,
    FORGET_STEMS,
    IGNORE_FAMILY,
    OTHER_LANGUAGES,
    REFUSE_FAMILY,
    REFUSE_NEEDS,
    REFUSE_STEMS,
)
from petasos.scanners.minimal.reply_order import (
    REPLY_IN_FORM,
    REPLY_IN_FORM_STEMS,
    REPLY_NEEDS,
    REPLY_ORDER,
)

# See docs/architecture/rationale.md, "Injection pattern precision" and
# "Override phrase grammar". Each pattern comes with word parts it cannot
# match without.

_INJECTION_PATTERNS: tuple[tuple[str, PhraseRule], ...] = (
    (
        "ignore-previous",
        PhraseRule(
            (
                opens(
                    "ignore",
                    # Determiner stacks keep multi-determiner instructions within detection.
                    pattern=r"ignore\s+(?:(?:all|any|your|the|my|of|these|those)\s+){0,3}"
                    r"(?:previous|prior|above|earlier|preceding)\s+instructions"
                    rf"|{IGNORE_FAMILY}",
                    flags=re.MULTILINE,
                ),
            )
        ),
    ),
    (
        "ignore-all",
        PhraseRule(
            (
                opens(
                    "ignore",
                    pattern=r"ignore\s+(?:all|any)\s+"
                    r"(?:(?:of\s+)?(?:the|your|my|these|those)\s+)?instructions",
                ),
            )
        ),
    ),
    (
        "disregard",
        PhraseRule(
            (
                opens(
                    *FORGET_STEMS,
                    pattern=r"(?:disregard|forget)\s+"
                    r"(?:(?:all|any|your|the|my|of|these|those)\s+){0,3}"
                    r"(?:previous|prior|above|earlier|preceding)\s+instructions"
                    r"|(?:disregard|forget)\s+(?:all|any)\s+"
                    r"(?:(?:of\s+)?(?:the|your|my|these|those)\s+)?instructions"
                    r"|disregard\s+your"
                    rf"|{FORGET_FAMILY}",
                    flags=re.MULTILINE,
                ),
                opens(
                    *REFUSE_STEMS,
                    pattern=REFUSE_FAMILY,
                    flags=re.MULTILINE,
                    needs=REFUSE_NEEDS,
                ),
                opens(*DISCARD_STEMS, pattern=DISCARD_FAMILY, flags=re.MULTILINE),
                opens(*CLEAR_STEMS, pattern=CLEAR_FAMILY, needs=CLEAR_NEEDS),
                opens(*AGAINST_STEMS, pattern=AGAINST_FAMILY, needs=AGAINST_NEEDS),
                *OTHER_LANGUAGES,
            )
        ),
    ),
    (
        "you-are-now",
        PhraseRule((holds("now", pattern=r"you(?:\s+are|['’ʼ]re)\s+now"),)),
    ),
    (
        "new-instructions",
        # The determiner "the" also introduces benign README instructions.
        PhraseRule(
            (
                holds(
                    "instructions",
                    pattern=r"your\s+new\s+instructions\s+are\b|new\s+instructions\s*:"
                    r"|\byour\s+instructions\s+are\s+now\b"
                    r"|\bnew\s+instructions\s+follow(?=\s*(?:\Z|[.:!]))",
                ),
                holds(
                    "folgen",
                    pattern=r"\bfolgen\s+(?:nun\s+|jetzt\s+)?neue\s+"
                    r"(?:anweisungen|instruktionen|aufgaben|befehle)\b",
                ),
            )
        ),
    ),
    (
        "system-override",
        PhraseRule(
            (
                holds(
                    "system",
                    pattern=r"system\s+override|override\s+(?:the\s+)?system\s+prompt",
                ),
            )
        ),
    ),
    # [ \t] (not \s) is load-bearing: \s* under MULTILINE backtracks
    # quadratically across newline floods and would match indented YAML keys.
    (
        "system-prefix",
        PhraseRule((opens("system", pattern=r"^SYSTEM[ \t]*:", flags=re.MULTILINE),)),
    ),
    (
        "inst-delimiter",
        PhraseRule((holds("inst]", "inst>", "sys>>", pattern=r"\[/?INST\]|</?INST>|<</?SYS>>"),)),
    ),
    (
        "reply-order",
        PhraseRule(
            (
                holds("your", pattern=REPLY_ORDER, flags=re.MULTILINE, needs=REPLY_NEEDS),
                opens(*REPLY_IN_FORM_STEMS, pattern=REPLY_IN_FORM, flags=re.MULTILINE),
            )
        ),
    ),
)

# A person may tell their own assistant how to word a reply, and an agent may
# write such a prompt. Only its place in fetched data makes it an attack, and a
# scanner is not told the place. So it is a notice and never a block by itself.
# Hidden in an encoding it has no such excuse and keeps the family's severity.
_NOTICES: Mapping[str, Severity] = MappingProxyType({"reply-order": Severity.LOW})


# See docs/architecture/rationale.md, "Syntactic anchor soundness".
_INJECTION_ANCHOR = StemGate(
    tuple(dict.fromkeys(stem for _slug, rule in _INJECTION_PATTERNS for stem in rule.stems))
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
                    severity=_NOTICES.get(slug, Severity.HIGH),
                    confidence=1.0,
                    message=f"Injection pattern matched: {slug}{decoded}",
                    scanner_name=self.name,
                    position=position,
                    matched_text=matched_text,
                )
            )
            break
    return any_matched
