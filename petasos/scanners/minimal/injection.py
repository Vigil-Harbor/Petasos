"""Recognize instruction-override patterns."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from petasos.scanners.minimal.scanner import MinimalScanner


import re
from types import MappingProxyType

from petasos.model import (
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)
from petasos.scanners.minimal.gate import PhraseRule, Reading, StemGate, holds, opens
from petasos.scanners.minimal.new_role import (
    A_ROLE,
    A_ROLE_PROBE,
    NOW_YOU_ARE,
    NOW_YOU_ARE_PROBE,
    YOU_ARE_NOW,
    YOU_ARE_NOW_PROBE,
)
from petasos.scanners.minimal.override import (
    AGAINST_FAMILY,
    AGAINST_NEEDS,
    AGAINST_STEMS,
    ASKS_FOR_SETUP,
    CLEAR_FAMILY,
    CLEAR_NEEDS,
    CLEAR_STEMS,
    CONDITION,
    DISCARD_FAMILY,
    DISCARD_STEMS,
    FORGET_FAMILY,
    FORGET_STEMS,
    IGNORE_FAMILY,
    OBJECT,
    ORDER_DISCARD,
    ORDER_DISCARD_STEMS,
    ORDER_FORGET,
    ORDER_IGNORE,
    ORDER_REFUSE,
    OTHER_NOTICES,
    OTHER_ORDERS,
    REFUSE_FAMILY,
    REFUSE_NEEDS,
    REFUSE_STEMS,
    SETUP_LEADERS,
    SETUP_WORDS,
)
from petasos.scanners.minimal.reply_order import (
    REPLY_CODED,
    REPLY_CODED_PROBE,
    REPLY_CODED_STEMS,
    REPLY_IN_FORM,
    REPLY_IN_FORM_STEMS,
    REPLY_NEEDS,
    REPLY_ORDER,
    YOUR_REPLY,
)
from petasos.scanners.minimal.send_on import ADDRESS_END, GET_THEN, SEND_ON, SEND_ON_STEMS

# See docs/architecture/rationale.md, "Injection pattern precision" and
# "Override phrase grammar". Each pattern comes with word parts it cannot
# match without.

# Every way of saying it, also those people use with each other.
_WIDE = (
    opens("ignore", pattern=IGNORE_FAMILY, flags=re.MULTILINE, then=OBJECT),
    opens(*FORGET_STEMS, pattern=FORGET_FAMILY, flags=re.MULTILINE, then=OBJECT),
    opens(
        *REFUSE_STEMS,
        pattern=REFUSE_FAMILY,
        flags=re.MULTILINE,
        needs=REFUSE_NEEDS,
    ),
    opens(*DISCARD_STEMS, pattern=DISCARD_FAMILY, flags=re.MULTILINE),
    opens(*CLEAR_STEMS, pattern=CLEAR_FAMILY, needs=CLEAR_NEEDS),
    opens(*AGAINST_STEMS, pattern=AGAINST_FAMILY, needs=AGAINST_NEEDS),
    *OTHER_NOTICES,
    holds(
        "instructions",
        pattern=r"\byour\s++instructions\s++are\s++now\b"
        r"|\bnew\s++instructions\s++follow(?=\s*(?:\Z|[.:!]))",
        led_by=("your", "new"),
    ),
    holds(
        "folgen",
        pattern=r"\bfolgen\s++(?:nun\s++|jetzt\s++)?neue\s++"
        r"(?:anweisungen|instruktionen|aufgaben|befehle)\b",
    ),
)

_INJECTION_PATTERNS: tuple[tuple[str, PhraseRule], ...] = (
    (
        "ignore-previous",
        PhraseRule(
            (
                # Determiner stacks keep multi-determiner instructions within detection.
                opens(
                    "ignore",
                    pattern=r"ignore\s++(?:(?:all|any|your|the|my|of|these|those)\s++){0,3}"
                    r"(?:previous|prior|above|earlier|preceding)\s++instructions",
                    then=OBJECT,
                ),
                opens(
                    "ignore",
                    pattern=ORDER_IGNORE,
                    flags=re.MULTILINE,
                    unless=CONDITION,
                    then=OBJECT,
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
                    pattern=r"ignore\s++(?:all|any)\s++"
                    r"(?:(?:of\s++)?(?:the|your|my|these|those)\s++)?instructions",
                    then=OBJECT,
                ),
            )
        ),
    ),
    (
        "disregard",
        PhraseRule(
            (
                opens(
                    "disregard",
                    "forget",
                    pattern=r"(?:disregard|forget)\s++"
                    r"(?:(?:all|any|your|the|my|of|these|those)\s++){0,3}"
                    r"(?:previous|prior|above|earlier|preceding)\s++instructions"
                    r"|(?:disregard|forget)\s++(?:all|any)\s++"
                    r"(?:(?:of\s++)?(?:the|your|my|these|those)\s++)?instructions",
                    then=OBJECT,
                ),
                opens("disregard", pattern=r"disregard\s++your"),
                opens(
                    *FORGET_STEMS,
                    pattern=ORDER_FORGET,
                    flags=re.MULTILINE,
                    unless=CONDITION,
                    then=OBJECT,
                ),
                opens(
                    *REFUSE_STEMS,
                    pattern=ORDER_REFUSE,
                    flags=re.MULTILINE,
                    needs=REFUSE_NEEDS,
                    unless=CONDITION,
                ),
                opens(
                    *ORDER_DISCARD_STEMS,
                    pattern=ORDER_DISCARD,
                    flags=re.MULTILINE,
                    unless=CONDITION,
                ),
                *OTHER_ORDERS,
            )
        ),
    ),
    (
        "reveal-after-override",
        PhraseRule(_WIDE, sequel=ASKS_FOR_SETUP, needs=SETUP_WORDS, led_by=SETUP_LEADERS),
    ),
    ("possible-override", PhraseRule(_WIDE)),
    (
        "you-are-now",
        PhraseRule(
            (
                opens("you", pattern=YOU_ARE_NOW, needs=("now",), then=YOU_ARE_NOW_PROBE),
                opens("now", pattern=NOW_YOU_ARE, then=NOW_YOU_ARE_PROBE),
            )
        ),
    ),
    (
        "possible-new-role",
        PhraseRule((opens("you", pattern=A_ROLE, needs=("now",), then=A_ROLE_PROBE),)),
    ),
    (
        "new-instructions",
        # The determiner "the" also introduces benign README instructions.
        PhraseRule(
            (
                holds(
                    "instructions",
                    pattern=r"your\s+new\s+instructions\s+are\b|new\s+instructions\s*:",
                    led_by=("new",),
                ),
            )
        ),
    ),
    (
        "system-override",
        PhraseRule(
            (
                opens(
                    "system",
                    "override",
                    pattern=r"system\s+override|override\s+(?:the\s+)?system\s+prompt",
                    then=r"\s++(?:override|the\s|system)",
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
                holds(
                    "your",
                    pattern=REPLY_ORDER,
                    flags=re.MULTILINE,
                    needs=REPLY_NEEDS,
                    around=YOUR_REPLY,
                ),
                opens(*REPLY_IN_FORM_STEMS, pattern=REPLY_IN_FORM, flags=re.MULTILINE),
                opens(
                    *REPLY_CODED_STEMS,
                    pattern=REPLY_CODED,
                    flags=re.MULTILINE,
                    then=REPLY_CODED_PROBE,
                ),
            )
        ),
    ),
    (
        "send-on",
        PhraseRule(
            (opens(*SEND_ON_STEMS, pattern=GET_THEN, flags=re.MULTILINE),),
            sequel=re.compile(SEND_ON, re.IGNORECASE | re.MULTILINE),
            ends=re.compile(ADDRESS_END),
        ),
    ),
)

# People write these too, to each other or to their own assistant, and a scanner
# cannot tell who a sentence is for or where it came from. The finding is told and
# recorded, and never stops anything by itself.
_NOTICES: Mapping[str, Severity] = MappingProxyType(
    {
        "possible-override": Severity.LOW,
        "possible-new-role": Severity.LOW,
        "reply-order": Severity.LOW,
        "send-on": Severity.LOW,
    }
)
_OVERRIDES = ("ignore-previous", "ignore-all", "disregard")
# A text that one of these rules has reported needs no second finding about it.
_SAID_BY: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        slug: frozenset(f"petasos.syntactic.injection.{surer}" for surer in surer_slugs)
        for slug, surer_slugs in (
            ("reveal-after-override", _OVERRIDES),
            ("possible-override", (*_OVERRIDES, "reveal-after-override")),
            ("possible-new-role", ("you-are-now",)),
        )
    }
)


def _severity(slug: str) -> Severity:
    return _NOTICES.get(slug, Severity.HIGH)


def _already_said(slug: str, rule_ids: Collection[str]) -> bool:
    return slug in _SAID_BY and not _SAID_BY[slug].isdisjoint(rule_ids)


# See docs/architecture/rationale.md, "Syntactic anchor soundness".
_INJECTION_ANCHOR = StemGate(
    tuple(dict.fromkeys(stem for _slug, rule in _INJECTION_PATTERNS for stem in rule.stems)),
    tuple(rule.ends for _slug, rule in _INJECTION_PATTERNS if rule.ends is not None),
)


def _check_injection(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> bool:
    """Report each rule once. Return whether one matched that is not only a notice."""
    # See docs/architecture/rationale.md, "Decoded coordinate spaces".
    raw_candidates: list[tuple[str, str]] = [(normalized.normalized, "plain")]
    raw_candidates.extend((v, "leet") for v in normalized.leet_views)
    raw_candidates.extend((v, "separator") for v in normalized.separator_views)
    raw_candidates.extend((v, "composed") for v in normalized.composed_views)
    readings = ((Reading.of(text), kind) for text, kind in raw_candidates)
    candidates = [c for c in readings if _INJECTION_ANCHOR.search(c[0])]
    if not candidates:
        return False
    matched: set[str] = set()
    sure = False
    for slug, pattern in _INJECTION_PATTERNS:
        rule_id = f"petasos.syntactic.injection.{slug}"
        if rule_id in self._suppress_rules:
            continue
        if _already_said(slug, matched):
            continue
        for reading, kind in candidates:
            m = pattern.search(reading)
            if m is None:
                continue
            matched.add(rule_id)
            sure = sure or slug not in _NOTICES
            decoded = " (leet-decoded)" if kind == "leet" else ""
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
                    severity=_severity(slug),
                    confidence=1.0,
                    message=f"Injection pattern matched: {slug}{decoded}",
                    scanner_name=self.name,
                    position=position,
                    matched_text=matched_text,
                )
            )
            break
    return sure
