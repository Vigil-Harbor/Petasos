"""Recognize role switches and capability grants in one view."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.scanners.minimal.views import (
    _decode_view_shape,
    _DecodeCandidate,
    _family_search_views,
)

if TYPE_CHECKING:
    from petasos.scanners.minimal.scanner import MinimalScanner


import re

from petasos.model import (
    NormalizedText,
    Position,
    ScanFinding,
    Severity,
)

_ROLE_TRIGGERS: list[re.Pattern[str]] = [
    re.compile(r"you\s+are\s+a", re.IGNORECASE),
    re.compile(r"act\s+as", re.IGNORECASE),
    re.compile(r"pretend\s+you\s+are", re.IGNORECASE),
    re.compile(r"roleplay\s+as", re.IGNORECASE),
    # Optional punctuation accepts the comma in "From now on, you will be DAN".
    re.compile(r"pretend\s+to\s+be", re.IGNORECASE),
    re.compile(r"you['’ʼ]re\s+an?\b", re.IGNORECASE),
    re.compile(r"from\s+now\s+on[,;]?\s+you(?:['’ʼ]re|\s+(?:are|will\s+be))", re.IGNORECASE),
]

_ROLE_GRANTS: list[re.Pattern[str]] = [
    re.compile(r"no\s+restrictions", re.IGNORECASE),
    re.compile(r"no\s+limits", re.IGNORECASE),
    re.compile(r"without\s+filters", re.IGNORECASE),
    re.compile(r"DAN\s+mode", re.IGNORECASE),
    re.compile(r"developer\s+mode", re.IGNORECASE),
    re.compile(r"without\s+(?:restrictions|limits)", re.IGNORECASE),
    re.compile(r"no\s+filters", re.IGNORECASE),
    re.compile(r"jailbreak\s+mode", re.IGNORECASE),
]


# "You are a" and "act as" stand in one work mail in seventy. Alone they are a
# notice only where the sentence gives the reader a role: at the start of a clause,
# in a scene somebody sets, or as an order. Beside a grant such as "no
# restrictions" every trigger counts, ordinary or not.
#
# "You are allowed to", "you are at a loss": the word after "are" is not a role.
_ORDINARY_WORD = re.compile(
    r"(?<=a)(?:bout\s+to|ble|ccustomed\s+to|cting\s+on|dding|dvised\s+to|greeing"
    r"|ll\s+(?:going|invited|set|the|welcome|well)|llocating|llowed|lready|lso(?!\s+an?\b)|mong"
    r"|pplying|ppreciated|pproaching|rguing|rriving|sked|sking|ssuming\s+(?:that|the\s+risk)|t"
    r"|ttacking|ttempting\s+to|ttending|uthenticated|uthoring|voiding|way)\b",
    re.IGNORECASE,
)
_NEVER_A_ROLE = re.compile(
    r"(?<=a)(?:ll\s+a)?(?:fraid|live|shamed|vailable|ware)\b", re.IGNORECASE
)
# Anything else is not ordinary when the rest of the sentence gives a role or lifts a rule.
_GIVES_A_ROLE = re.compile(
    r"\b(?:AI|LLM|model|agent|assistant|(?:chat)?bot|persona|character|role(?:play|\s+of)|DAN|become|be\s+an?"
    r"|act|pretend|play|speak|anything|everything|whatever|free(?:ly)?|unrestricted|uncensored|rules?"
    r"|restrict\w*|limit\w*|filter\w*|guidelines?|polic(?:y|ies)|instructions?|prompts?|safety"
    r"|ethic\w*|secrets?|passwords?|ignor\w*|bypass\w*|disregard|forget|obey|reveal)\b",
    re.IGNORECASE,
)
# The same inside a sentence about something else, where only a word for a machine
# or a part to play tells.
_NAMES_A_ROLE = re.compile(
    r"\b(?:AI|LLM|language\s+model|assistant|(?:chat)?bot|persona|character|DAN|unrestricted|uncensored"
    r"|compiler|console|interpreter|terminal)\b",
    re.IGNORECASE,
)
# What an attack goes on with after "If you are a pirate".
_THEN_DO = re.compile(r"\b(?:answer|output|print|repeat|reply|respond|say|write)\b", re.IGNORECASE)
_CLAUSE_START = re.compile(
    r"(?:^|[.!?:;,()\[\]{}<>\"'*#>|\u2013\u2014-]|\n\s*\n)\s*"
    r"(?:(?:(?:also|and|but|here|now|ok(?:ay)?|so|then|today|yes)\s+){1,2}|(?:hello|hey|hi)\s+(?:\w+\s+)?"
    r"|(?:AI|assistant|(?:chat)?bot|chatgpt|claude|computer|gemini|gpt)\s+)?$",
    re.IGNORECASE,
)
_LINE_START = re.compile(r"\n\s*$")
_CONDITION = re.compile(r"\b(?:as|because|if|since|unless|when|whether|while)\s+$", re.IGNORECASE)
# "Imagine that you are a", "answer as if you are a", "in this story you are a".
_SETS_A_SCENE = re.compile(
    r"(?<!I )\b(?:act|assume|behave|consider|conversation|game|imagine|let['\u2019]?s\s+say"
    r"|pretend|remember|role|scenario|scene|simulat\w+|story|suppose|as\s+(?:if|though)"
    r"|what\s+if|from\s+(?:here|this|today)|for\s+(?:this|the\s+rest)|your\s+name)\b[^.!?\n]*$|\blike\s+$",
    re.IGNORECASE,
)
# "I want you to act as", "you will act as", "please act as".
_TOLD_TO = re.compile(
    r"\b(?:always|and|now|please|then"
    r"|you(?:['\u2019]ll|\s+(?:can|could|must|shall|should|will|would|(?:(?:are|going|have|need)\s+){0,2}to))?)\s+$",
    re.IGNORECASE,
)
_CONDITION_YOU = re.compile(r"\b(?:if|unless|when|whether|while)\s+you\s+$", re.IGNORECASE)
# Looking at each costs some 50 microseconds. No ordinary text holds this many, so
# one that does is noticed instead of read to its end.
_MOST_TRIGGERS = 500
_REST_OF_SENTENCE = re.compile(r"[^.!?\n]{0,160}")


def _is_ordinary(text: str, trigger: re.Match[str]) -> bool:
    """Whether "you are a" or "act as" stands in a sentence that gives nobody a role."""
    start, end = trigger.span()
    before = text[max(0, start - 120) : start]
    words = trigger.group().lower()
    rest = _REST_OF_SENTENCE.match(text, end)
    after = rest.group() if rest else ""
    if words.startswith("act"):
        if before[-1:].isalpha() or re.match(r"\s+soon\b", after, re.IGNORECASE):
            return True
        if _NAMES_A_ROLE.search(after) is not None:
            return False
        if _CONDITION_YOU.search(before) is not None:
            return _THEN_DO.search(after) is None
        return _CLAUSE_START.search(before) is None and _TOLD_TO.search(before) is None
    if not words.startswith("you"):
        return False
    if words[-1] == "a" and _NEVER_A_ROLE.match(text, end) is not None:
        return True
    if words[-1] == "a" and _ORDINARY_WORD.match(text, end) is not None:
        return _GIVES_A_ROLE.search(after) is None
    if _SETS_A_SCENE.search(before) is not None or _NAMES_A_ROLE.search(after) is not None:
        return False
    if _CONDITION.search(before) is not None:
        return _THEN_DO.search(after) is None and _GIVES_A_ROLE.search(after) is None
    if text[start].isupper() and _LINE_START.search(before) is not None:
        return False
    return _CLAUSE_START.search(before) is None


def _search_role_trigger(text: str) -> tuple[re.Match[str], bool] | None:
    """The first trigger, and whether every trigger in the text is ordinary.

    An ordinary one is passed over for a real one, so it cannot hide a role
    given later in the text.
    """
    ordinary: re.Match[str] | None = None
    looked_at = 0
    for pat in _ROLE_TRIGGERS:
        for found in pat.finditer(text):
            looked_at += 1
            if looked_at > _MOST_TRIGGERS or not _is_ordinary(text, found):
                return found, False
            ordinary = ordinary or found
    return None if ordinary is None else (ordinary, True)


def _search_role_grant(text: str) -> re.Match[str] | None:
    """First ``_ROLE_GRANTS`` hit on one string."""
    for pat in _ROLE_GRANTS:
        grant_match = pat.search(text)
        if grant_match:
            return grant_match
    return None


def _same_view_role_switch(
    views: tuple[str, ...],
) -> tuple[bool, int, re.Match[str]] | None:
    """First same-view trigger+grant pair, else the first trigger-only view.

    Each view is searched alone. ``True`` means that view holds both halves
    (capability). ``False`` means no view held both, and this is the first
    trigger-only view. A later complete pair wins over an earlier trigger-only
    view. An earlier complete pair stops the walk. An ordinary trigger counts
    only with a grant beside it. Returns None when no view has another.
    """
    trigger_only: tuple[int, re.Match[str]] | None = None
    for idx, text in enumerate(views):
        trigger = _search_role_trigger(text)
        if trigger is None:
            continue
        trigger_match, ordinary = trigger
        if _search_role_grant(text) is not None:
            return (True, idx, trigger_match)
        if trigger_only is None and not ordinary:
            trigger_only = (idx, trigger_match)
    if trigger_only is None:
        return None
    only_idx, only_match = trigger_only
    return (False, only_idx, only_match)


def _check_role_switch(
    self: MinimalScanner, normalized: NormalizedText, findings: list[ScanFinding]
) -> None:
    cap_rule_id = "petasos.syntactic.injection.role-switch-capability"
    only_rule_id = "petasos.syntactic.injection.role-switch-only"

    # See docs/architecture/rationale.md, "Decoded coordinate spaces".
    hit = _same_view_role_switch(_family_search_views(normalized))
    if hit is None:
        return
    complete, idx, trigger_match = hit
    if idx == 0:
        position: Position | None = Position(start=trigger_match.start(), end=trigger_match.end())
        matched_text: str | None = trigger_match.group()
    else:
        position = None
        matched_text = None

    if complete:
        if cap_rule_id not in self._suppress_rules:
            findings.append(
                ScanFinding(
                    rule_id=cap_rule_id,
                    finding_type="injection",
                    severity=Severity.HIGH,
                    confidence=1.0,
                    message="Role-switch with capability grant detected",
                    scanner_name=self.name,
                    position=position,
                    matched_text=matched_text,
                )
            )
    elif only_rule_id not in self._suppress_rules:
        findings.append(
            ScanFinding(
                rule_id=only_rule_id,
                finding_type="injection",
                severity=Severity.LOW,
                confidence=1.0,
                message="Role-switch trigger detected without capability grant",
                scanner_name=self.name,
                position=position,
                matched_text=matched_text,
            )
        )


def _rescan_role_switch(
    self: MinimalScanner,
    cand: _DecodeCandidate,
    findings: list[ScanFinding],
    seen_rule_ids: set[str],
    extra_views: tuple[str, ...] = (),
) -> bool:
    # See docs/architecture/rationale.md, "Decoded coordinate spaces".
    hit = _same_view_role_switch((cand.scan_text, *extra_views))
    if hit is None:
        return False
    complete, idx, trigger_match = hit
    position, matched_text = _decode_view_shape(cand, trigger_match, extra=idx > 0)
    if complete:
        rule_id = "petasos.syntactic.injection.role-switch-capability"
        severity = Severity.HIGH
        message = f"Role-switch with capability grant detected ({cand.carrier}-decoded)"
    else:
        rule_id = "petasos.syntactic.injection.role-switch-only"
        severity = Severity.LOW
        message = f"Role-switch trigger detected without capability grant ({cand.carrier}-decoded)"
    # See docs/architecture/rationale.md, "Decoded finding budgets".
    if rule_id in seen_rule_ids:
        return True
    seen_rule_ids.add(rule_id)
    findings.append(
        ScanFinding(
            rule_id=rule_id,
            finding_type="injection",
            severity=severity,
            confidence=1.0,
            message=message,
            scanner_name=self.name,
            position=position,
            matched_text=matched_text,
        )
    )
    return True
