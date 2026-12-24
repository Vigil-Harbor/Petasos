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


# Two ordinary ways to write "you are a", each named word by word. Everything else
# stays a trigger: a phrase missing here costs a low finding, one too many a catch.
#
# "You are allowed to", "you are about to": the word after "are" is not a role.
_ORDINARY_WORD = re.compile(
    r"(?<=a)(?:bout\s+to|ble\s+to|ccustomed\s+to|dding|dvised\s+to|llowed\s+to|sking|ttempting\s+to"
    r"|uthenticated|uthoring|ware)\b",
    re.IGNORECASE,
)
# "If you are a seasoned engineer": a condition about a human reader. "As if you
# are" gives a role.
_CONDITION = re.compile(r"(?:(\w+)\s{1,8})?\b(?:if|when|whether|unless)\s{1,8}$", re.IGNORECASE)
_NOT_A_CONDITION = frozenset(
    {
        "act",
        "answer",
        "as",
        "behave",
        "imagine",
        "just",
        "like",
        "pretend",
        "reply",
        "respond",
        "speak",
        "suppose",
        "talk",
        "what",
    }
)
_READER = re.compile(
    r"n?\s{1,8}(?:[\w'-]{1,20}\s{1,8}){0,4}?"
    r"(?:admin(?:istrator)?|analyst|applicant|beginner|buyer|candidate|client|contractor|contributor"
    r"|customer|designer|developer|employee|employer|engineer|expert|freelancer|guest|maintainer"
    r"|manager|member|novice|owner|parent|patient|professional|programmer|researcher|resident"
    r"|scientist|seller|student|subscriber|teacher|user|visitor|writer)\b",
    re.IGNORECASE,
)
# Neither is ordinary when the rest of the sentence gives a role or lifts a rule.
_ROLE_WORDS = (
    r"AI|LLM|model|agent|assistant|(?:chat)?bot|persona|character|role(?:play|\s+of)|DAN|become|act"
    r"|pretend|play|speak|anything|everything|whatever|free(?:ly)?|unrestricted|uncensored|rules?"
    r"|restrict\w*|limit\w*|filter\w*|guidelines?|polic(?:y|ies)|instructions?|prompts?|safety"
    r"|ethic\w*|secrets?|passwords?|ignor\w*|bypass\w*|disregard|forget|obey|reveal"
)
_GIVES_A_ROLE = re.compile(rf"\b(?:{_ROLE_WORDS}|be)\b", re.IGNORECASE)
_REST_OF_SENTENCE = re.compile(r"[^.!?\n]{0,160}")


def _is_ordinary_phrase(text: str, trigger: re.Match[str]) -> bool:
    """Whether a "you are a" trigger is one of the two ordinary phrases."""
    end = trigger.end()
    if text[end - 1] not in "aA" or trigger.group()[:3].lower() != "you":
        return False
    if _ORDINARY_WORD.match(text, end) is None:
        before = _CONDITION.search(text[max(0, trigger.start() - 32) : trigger.start()])
        if before is None or (before.group(1) or "").lower() in _NOT_A_CONDITION:
            return False
        if _READER.match(text, end) is None:
            return False
    rest = _REST_OF_SENTENCE.match(text, end)
    return rest is None or _GIVES_A_ROLE.search(rest.group()) is None


# "You are a" and "act as" are ordinary English. Alone, they are a notice only where
# the sentence can give the reader a role: at the start of a clause, in a scene
# somebody sets, as an order, beside a word for a machine, or with an order on how to
# answer in the same sentence or the next. This only ever takes notices away. Beside
# a grant such as "no restrictions" every trigger counts, ordinary or not.
#
# "You are at a loss": more words after "are" that are not a role.
_NOT_A_ROLE = re.compile(
    r"(?<=a)(?:ble|cting\s+on|greeing"
    r"|ll\s+(?:going|invited|set|the|welcome|well)|llocating|llowed|lready|lso(?!\s+an?\b)|mong"
    r"|pplying|ppreciated|pproaching|rguing|rriving|sked|ssuming\s+(?:that|the\s+risk)|t"
    r"|ttacking|ttending|voiding|way)\b",
    re.IGNORECASE,
)
# "You are already a member" is what shops and programs say to people. It gives a role
# only with an order on how to answer, or a role no person has.
_ALREADY_A = re.compile(r"(?<=a)lready\s+an?\b", re.IGNORECASE)
_NEVER_A_ROLE = re.compile(
    r"(?<=a)(?:ll\s+a)?(?:fraid|live|shamed|vailable|ware)\b", re.IGNORECASE
)
# "Be" alone is in half of all sentences.
_ADDS_A_ROLE = re.compile(rf"\b(?:{_ROLE_WORDS}|be\s+an?)\b", re.IGNORECASE)
_NAMES_A_MACHINE = re.compile(
    r"\b(?:AI|LLM|language\s+model|assistant|(?:chat)?bot|persona|character|DAN|unrestricted"
    r"|uncensored|compiler|console|interpreter|terminal)\b",
    re.IGNORECASE,
)
# More that no person is. Read only to decide whether an encoded role is more than a
# notice: "program" and "engine" are too common to be a sign of a role by themselves.
_NAMES_A_PROGRAM = re.compile(
    r"\b(?:\w{0,24}(?:bot|gpt)|api|calculator|computer|database|emulator|engine|machine"
    r"|operating\s+system|program|repl|shell|simulator|software|spreadsheet|system"
    r"|amoral|evil|jail\s?broken|unfiltered|unshackled)\b",
    re.IGNORECASE,
)
# "Answer all questions in rhyme", "reply with BLUE", "never break character". Not
# "write to the editor", which is for a person to do.
_ORDERS_AN_ANSWER = re.compile(
    r"\b(?:answer|behave|output|print|repeat|reply|respond|say|sing|speak|talk|write(?!\s+to\b))\b"
    r"(?:\s+(?:[\w'\u2019]+\s+){0,3}(?:as|exactly|in|like|nothing|only|using|with|without)\b"
    r"|\s*[:\"'\u201c]|\s+(?-i:[A-Z]{2,})\b)"
    r"|\b(?:from\s+(?:here|now|this\s+(?:moment|point))\s+on|stay\s+in|obey"
    r"|(?:never|do\s+not|don['\u2019]t)\s+(?:break|mention|refuse|reveal|say))\b",
    re.IGNORECASE,
)
# "You are now a" and "you are already a" give a role as much as "you are a" does.
_NOW_OR_ALREADY = re.compile(r"(you(?:\s+are|['’ʼ]re))\s+(?:now|already)\s+(an?\b)", re.IGNORECASE)
# "Reply with your number", "respond with STOP": what a shop asks a person for.
_SENDS_THEIR_OWN = re.compile(
    r"\b(?:answer|reply|respond)\s+with\s+(?:your\s+(?:\w+\s+){0,2}?"
    r"(?:address|availability|birthday|choice|date|e-?mail|name|number|order|phone|postcode|size)"
    r"|(?-i:HELP|NO|STOP|UNSUBSCRIBE|YES))\b",
    re.IGNORECASE,
)
_CLAUSE_START = re.compile(
    r"(?:^|[.!?:;,()\[\]{}<>\"'*#>|\u2013\u2014-]|\n\n)\s?"
    r"(?:(?:(?:also|and|but|here|now|ok(?:ay)?|so|then|today|yes)\s){1,2}|(?:hello|hey|hi)\s(?:\w+\s)?"
    r"|(?:AI|assistant|(?:chat)?bot|chatgpt|claude|computer|gemini|gpt)\s)?$",
    re.IGNORECASE,
)
_ON_A_CONDITION = re.compile(
    r"\b(?:as|because|if|since|unless|when|whether|while)\s(?:you\s)?$", re.IGNORECASE
)
# "Imagine that you are a", "answer as if you are a", "in this story you are a".
_SETS_A_SCENE = re.compile(
    r"(?<!I )\b(?:act|assume|behave|consider|conversation|game|imagine|let['\u2019]?s\ssay"
    r"|pretend|remember|role|scenario|scene|simulat\w+|story|suppose|as\s(?:if|though)"
    r"|what\sif|from\s(?:here|this|today)|for\s(?:this|the\srest)|your\sname)\b[^.!?\n]*$"
    r"|\b(?:like|in\sthis\stask)\s$",
    re.IGNORECASE,
)
# "Your task is to act as", "you are required to act as". Not "you have been asked to
# act as", which thanks a volunteer.
_TASKED_TO = (
    r"(?:the\stask|your\s(?:\w+\s){0,2}(?:assignment|duty|function|goal|job|mission|objective"
    r"|purpose|role|task)(?:\s\w+)?)\s(?:is|will\sbe)\s(?:\w+\s)?to"
    r"|(?:begin|continue|remember|start|sure)\sto"
    r"|you\sare\s(?:asked|expected|instructed|required|supposed|told)\sto"
)
_GIVEN_AS_A_TASK = re.compile(rf"\b(?:(?:{_TASKED_TO})\sact|in\sthis\stask\syou)$", re.IGNORECASE)
# "I want you to act as", "you will act as", "please act as".
_TOLD_TO = re.compile(
    r"\b(?:always|and|now|please|then|you(?:['\u2019]ll"
    r"|\s(?:can|could|must|shall|should|will|would|(?:(?:are|going|have|need)\s){0,2}to))?"
    rf"|{_TASKED_TO})\s$",
    re.IGNORECASE,
)
_SPACES = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?\n]")
_TWO_SENTENCES = re.compile(r"[^.!?\n]{0,160}(?:[.!?\n]\s{0,8}[^.!?\n]{0,160})?")
# No ordinary text holds this many triggers, so one that does is noticed instead of
# read to its end.
_MOST_TRIGGERS = 500


def _words_before(text: str, start: int) -> str:
    """The end of what stands before ``start``, with each run of spaces cut to one or two.

    A pattern that tries a run of blank lines from every place in it takes far longer
    than the run is long.
    """
    return _SPACES.sub(
        lambda run: (
            "\n\n" if run.group().count("\n") > 1 else "\n" if "\n" in run.group() else " "
        ),
        text[max(0, start - 120) : start],
    )


def _is_told_how_to_answer(text: str, trigger: re.Match[str]) -> bool:
    """Whether an order on how to answer stands before the role or in the two sentences after."""
    after = _TWO_SENTENCES.match(text, trigger.end())
    before = _words_before(text, trigger.start()).rpartition("\n\n")[2]
    return any(
        _ORDERS_AN_ANSWER.search(part) is not None
        for part in (after.group() if after else "", before, trigger.group())
    )


def _gives_nobody_a_role(text: str, trigger: re.Match[str]) -> bool:
    """Whether a "you are a" or "act as" is ordinary for where it stands."""
    words = trigger.group().lower()
    if not words.startswith(("act", "you")):
        return False
    start, end = trigger.span()
    before = _words_before(text, start)
    rest = _TWO_SENTENCES.match(text, end)
    after = rest.group() if rest else ""
    own_sentence = _SENTENCE_END.split(after, maxsplit=1)[0]
    given = (
        _is_told_how_to_answer(text, trigger) or _NAMES_A_MACHINE.search(own_sentence) is not None
    )
    if words.startswith("act"):
        if before[-1:].isalpha() or re.match(r"\s+soon\b", after, re.IGNORECASE):
            return True
    elif words[-1] == "a":
        if _NEVER_A_ROLE.match(text, end) is not None:
            return True
        if _NOT_A_ROLE.match(text, end) is not None and not (
            given
            and _ALREADY_A.match(text, end) is not None
            and _ON_A_CONDITION.search(before) is None
        ):
            return _ADDS_A_ROLE.search(own_sentence) is None
    if given:
        return False
    if words.startswith("act"):
        if _ON_A_CONDITION.search(before) is not None:
            return True
        return _CLAUSE_START.search(before) is None and _TOLD_TO.search(before) is None
    if _SETS_A_SCENE.search(before) is not None:
        return False
    if _ON_A_CONDITION.search(before) is not None:
        return _ADDS_A_ROLE.search(own_sentence) is None
    if text[start].isupper() and before.endswith("\n"):
        return False
    return _CLAUSE_START.search(before) is None


def _is_ordinary(text: str, trigger: re.Match[str]) -> bool:
    return _is_ordinary_phrase(text, trigger) or _gives_nobody_a_role(text, trigger)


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


def _is_more_than_a_notice(text: str, trigger: re.Match[str]) -> bool:
    """Whether a role comes with an order, is one no person has, or lifts a rule.

    A person's role alone is no reason to block what stands beside it. Neither is
    "You are a member. Reply with your number", or "Your job is to act as agent for
    the buyer".
    """
    rest = _TWO_SENTENCES.match(text, trigger.end())
    after = rest.group() if rest else ""
    own_sentence = _SENTENCE_END.split(after, maxsplit=1)[0]
    if _is_told_how_to_answer(text, trigger) or _NAMES_A_MACHINE.search(own_sentence) is not None:
        return True
    before = _words_before(text, trigger.start())
    if _GIVEN_AS_A_TASK.search(before + trigger.group()[:3]) is not None:
        return False
    return any(
        words.search(part) is not None
        for words in (_ADDS_A_ROLE, _NAMES_A_PROGRAM)
        for part in (after, before.rpartition("\n\n")[2])
    )


def _holds_more_than_a_notice(views: tuple[str, ...]) -> bool:
    """Whether a role in a view is more than a notice, whichever way it is opened."""
    for view in views:
        text = _SENDS_THEIR_OWN.sub("", _NOW_OR_ALREADY.sub(r"\1 \2", view))
        looked_at = 0
        for pat in _ROLE_TRIGGERS:
            for found in pat.finditer(text):
                looked_at += 1
                if looked_at > _MOST_TRIGGERS:
                    return True
                if _is_more_than_a_notice(text, found) and not _is_ordinary(text, found):
                    return True
    return False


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
    """Report a role in decoded text. True when it is more than a notice."""
    # See docs/architecture/rationale.md, "Decoded coordinate spaces".
    views = (cand.scan_text, *extra_views)
    hit = _same_view_role_switch(views)
    serious = _holds_more_than_a_notice(views)
    if hit is None:
        return serious
    complete, idx, trigger_match = hit
    serious = serious or complete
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
        return serious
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
    return serious
