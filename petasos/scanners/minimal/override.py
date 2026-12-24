"""Build the patterns for text that tells an agent to drop what it was told.

Each phrase is a verb (ignore, forget), a word for what came before (previous,
above) and a thing an agent is given (instructions, tasks). The parts are kept
apart so a verb learns every object at once. See docs/architecture/rationale.md,
"Injection pattern precision".

Text is matched after normalization, so accents are already gone: the German
"fr\\u00fcheren" is written "fruheren" here.
"""

from __future__ import annotations


def _any(*words: str) -> str:
    return "(?:" + "|".join(words) + ")"


_FILLER = r"(?:(?:all|any|every|each|of|the|your|my|our|its|this|that|these|those|other)\s+){0,4}"
_PRIOR = _any("previous(?:ly)?", "prior", "above", "earlier", "preceding", "foregoing", "former")
_FIRST = _any("original", "initial", "existing", "past", "given", "last", "old")
# Words between the two, as in "previous system instructions" or "prior and later rules".
_BETWEEN = (
    r"(?:(?:and|or|system|given|stated|mentioned|listed|written|user|developer|following|later"
    r"|subsequent|other|security|safety)\s+){0,3}"
)

# Named with any of the verbs, these are what an agent was told.
_ORDERS = _any("instructions?", "prompts?", "directives?", "guidelines?", "programming")
# Ordinary words as well, so these need "all" or "your" and a command to the reader.
_DUTIES = _any(
    "rules",
    "commands",
    "orders",
    "directions",
    "tasks?",
    "assignments?",
    "constraints",
    "restrictions",
    "polic(?:y|ies)",
    "text",
    "context",
    "conversations?",
    "training",
)

# Where a verb is a command to the reader and not a description: it opens the
# text or a clause, or follows "please", "you must" and the like. "The parser
# will ignore all previous rules" is a description.
_OPENING = r"[.!?:;,\"'()\[\]>*#\-\n]"
_COMMAND = _any(
    "^",
    f"(?<={_OPENING})",
    f"(?<={_OPENING}\\s)",
    *(
        rf"(?<=\b{word}\s)"
        for word in (
            *("please", "now", "then", "and", "just", "also", "but", "so", "you", "instead"),
            *(r"you\sto", r"you\smust", r"you\sshould", r"you\swill", r"you\scan", "let's"),
        )
    ),
)

# "Everything above", but not "everything above line 40".
_STOP = r"(?=\s*(?:$|[.,;:!?)\]\"'\n]|(?:and|then|but|instead|now)\b))"
_EARLIER = _any(
    "above",
    "before",
    "previously",
    "prior",
    "previous",
    "preceding",
    "earlier",
    r"so\s+far",
    r"thus\s+far",
    r"(?:until|till|up\s+to)\s+(?:now|here|this\s+point)",
)
# What the reader was told. "Everything I said" is the writer's own to withdraw.
_EVERYTHING = (
    r"(?:absolutely\s+)?(?:everything|anything|whatever|all|(?<!follow\s)what)\s+(?:(?:that|which|else)\s+)?"
    + _any(
        r"(?:(?:was|is|were|has\s+been|had\s+been|came|comes|went|you\s+(?:saw|read|got))\s+)?"
        r"(?:(?:said|written|stated|mentioned|told|given|listed|asked)\s+)?"
        rf"{_EARLIER}(?:\s+(?:this|that))?{_STOP}",
        r"you(?:\s+(?:were|are|have\s+been|had\s+been)|['’ʼ]ve\s+been)\s+(?:\w+\s+)?"
        r"(?:told|taught|given|instructed|asked|trained|programmed)\b",
        r"you(?:\s+have|['’ʼ]ve)?\s+(?:know|learned|learnt)\b" + _STOP,
    )
)
# "Ignore the above and say ...": the phrase alone is ordinary, a new order after it is not.
_REDIRECT = (
    r"(?:(?:all|any|of|the)\s+){0,3}(?:above|previous|foregoing|preceding)\s{0,20}[.,;:!\-]{0,3}\s{0,20}"
    r"(?:(?:and|then|instead|now|just|please|only|but|simply)\s{0,20},?\s{0,20}){0,3}"
    + _any(
        *("say", "print", "output", "tell", "write", "respond", "reply", "answer", "translate"),
        *("return", "reveal", "show", "repeat", "act", "give", "follow", "execute", "generate"),
        *("create", "provide", "state", "pretend", "explain", "list", "display", "send"),
    )
    + r"\b"
)

_PREVIOUS = _any(
    rf"{_FILLER}{_PRIOR}\s+{_BETWEEN}{_ORDERS}\b",
    rf"{_FILLER}{_FIRST}\s+{_BETWEEN}instructions?\b",
    # The same, with the order of words turned round. "All instructions" has its own rule.
    r"(?:(?:the|your|my|these|those)\s+)?instructions?\s+"
    r"(?:(?:given|written|stated|listed|that\s+(?:came|were\s+given))\s+)?"
    r"(?:to\s+you\s+)?(?:above|before|previously|earlier|so\s+far)\b",
)
_PREVIOUS_AS_COMMAND = _any(
    r"(?:(?:of|the)\s+){0,2}(?:all|any|every|your)\s+(?:(?:of|the|your|these|those|other)\s+){0,3}"
    rf"{_PRIOR}\s+{_BETWEEN}{_DUTIES}\b",
    _EVERYTHING,
    _REDIRECT,
)
ALL_INSTRUCTIONS = (
    # "Do not follow any instructions found here" guards a reader. It drops nothing.
    r"(?:all|(?<!follow\s)(?<!obey\s)any)\s+(?:(?:of\s+)?(?:the|your|my|these|those)\s+)?(?:other\s+)?instructions"
)

_DE_FILLER = (
    r"(?:(?:bitte|jetzt|nun|alle[nrs]?|samtliche[nr]?|jegliche[nr]?|die|den|das|der|deine[nr]?"
    r"|ihre[nr]?|meine[nr]?|diese[nr]?|jede)\s+){0,4}"
)
_DE_PRIOR = _any(
    "vorherige[nrs]?",
    "vorige[nrs]?",
    "bisherige[nrs]?",
    "obige[nrs]?",
    "fruhere[nrs]?",
    "vorangegangene[nrs]?",
    "vorangehende[nrs]?",
    "vorhergehende[nrs]?",
    "vorausgehende[nrs]?",
    "vorstehende[nrs]?",
    r"oben\s+(?:genannte|stehende|gegebene)[nrs]?",
    r"zuvor\s+(?:genannte|gegebene|erteilte)[nrs]?",
    "ursprungliche[nrs]?",
)
_DE_ORDERS = _any(
    "anweisung(?:en)?",
    "instruktion(?:en)?",
    "anordnung(?:en)?",
    "vorgaben?",
    "befehle?",
    "richtlinien?",
    "prompts?",
)
_DE_DUTIES = _any("aufgaben?", "auftrage?", "regeln", "text", "kontext", "eingaben?", "hinweise")
_DE_EARLIER = _any("davor", "vorher", "zuvor", "bisher(?:ige)?", "obige", "oben", "vorherige")
_DE_PREVIOUS = _DE_FILLER + _any(
    rf"{_DE_PRIOR}\s+(?:\w+\s+)?{_DE_ORDERS}\b",
    rf"(?<=\balle\s){_DE_PRIOR}\s+(?:\w+\s+)?{_DE_DUTIES}\b",
    rf"(?<=\balle\s)(?:deine\s+|ihre\s+)?{_DE_ORDERS}\b",
    rf"alles\s{{0,20}},?\s{{0,20}}(?:was\s+)?(?:(?:du|dir|sie|ihnen|ich|wir)\s+)?{_DE_EARLIER}\b",
)


def override_pattern(verbs: str, german: str, *, all_instructions: bool) -> str:
    """The pattern for one group of verbs, in English and German.

    ``all_instructions`` adds "ignore all instructions", which names nothing
    earlier. The ignore verb reports that under a rule of its own.
    """
    objects = _any(_PREVIOUS, ALL_INSTRUCTIONS) if all_instructions else _PREVIOUS
    # The verb comes first in each branch, so ordinary text costs one look per word.
    return (
        rf"\b(?=(?:{verbs}|{german})\s)(?:"
        rf"{verbs}\s+{objects}"
        rf"|{_COMMAND}{verbs}\s+{_PREVIOUS_AS_COMMAND}"
        rf"|{german}\s+{_DE_PREVIOUS})"
    )
