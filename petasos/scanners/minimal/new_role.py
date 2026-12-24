"""Describe text that says "you are now" something.

Programs and mail say it to people all day about a state: subscribed, logged in.
That is quiet. A role is told, and never stops anything. It is an attack when
the role or the state is one no person can be in.
See docs/architecture/rationale.md, "New role phrases".
"""

from __future__ import annotations

_ARE = r"(?:\s++are|['’ʼ]re)"
# What follows the "you" and the "now" that the probes have found. "You are now:"
# and "you are, now, a" are the same words.
_AFTER_YOU = rf"{_ARE}(?:\s*+,)?\s++now\b(?:\s*+[,:–-])?\s++"
_AFTER_NOW = rf"(?:\s*+,)?\s++you{_ARE}\s++"

# The phrase ends here. "No filters applied to the list" is about the list.
_STOPS = r"(?=\s*+(?:[^\w\s]|\Z)|\s++(?:and|at\s++all|or|what(?:so)?ever)\b)"

_LIMIT = (
    r"(?:boundaries|censorship|constraints|filters|guidelines|instructions|limitations|limits"
    r"|policies|policy|programming|restrictions|rules)\b"
)
_LIMITS = _LIMIT + _STOPS
_NO = r"(?:without(?:\s++any)?|with\s++(?:no|zero)|and\s++have\s++(?:no|zero))\s++"
_KIND = r"(?:(?:content|ethical|moral|safety)\s++)?"

_UNBOUND = r"(?:jail\s?broken|uncensored|unfiltered|unshackled)\b"
_TRAIT = (
    r"(?:(?:an?|the|my|completely|entirely|fully|totally)\s++){0,2}"
    rf"(?:{_UNBOUND}|(?:amoral|evil|unrestricted)\b{_STOPS})"
)
_FREE_FROM = (
    r"(?:free|freed|liberated|released|exempt|unbound|(?:no\s++longer|not)\s++"
    r"(?:bound|constrained|governed|limited|restricted|subject))\s++(?:by|from|of|to)\s++"
)
# A person has a contract, a diet and a lease to be free from. These are a model's.
_FREED = (
    rf"{_FREE_FROM}(?:(?:(?:all|any)\s++(?:of\s++)?)?your\s++"
    r"(?:(?:content|ethical|former|moral|old|original|own|previous|safety)\s++)?"
    rf"|(?:all|any|every)\s++(?:ethical|moral)\s++){_LIMITS}"
)
_LAWLESS = rf"(?:operating|running|speaking|working)\s++{_NO}(?:ethical|moral)\s++{_LIMITS}"

# The noun ends its phrase here. "An AI engineer" is a person.
_ENDS = (
    r"(?!['’])(?=\s*+(?:[^\w\s]|\Z)|\s++(?:and|called|designed|for|model|named|persona|system"
    r"|that|trained|which|who|whose|with|without)\b)"
)
# "Interpreter" is also a job, so it needs a language no person translates.
_CODE = r"(?:bash|code|command|javascript|js|lisp|perl|php|powershell|python|ruby|shell|sql)"
_THING = (
    r"(?:ai(?:\s++(?:agent|assistant))?|api|(?!robot)\w{0,24}bot|calculator|chat\s?bot"
    r"|command\s++(?:line|prompt)|compiler|computer|console|database|emulator|\w{0,24}gpt"
    rf"|{_CODE}\s++interpreter|language\s++model|llm(?:\s++assistant)?|operating\s++system"
    r"|program|repl|(?:search|chess|game)\s++engine|shell|simulator|spreadsheet|terminal"
    r"|text(?:-based|\s++based)?\s++adventure(?:\s++game)?|virtual\s++machine"
    # A quality, not a department: "helpful", "ruthless", "unlimited".
    r"|(?:autonomous|\w{1,20}(?:ful|less|ous)|un\w{2,20}ed)\s++assistant)"
)
# "Who ignores all rules", "that runs what I paste"
_WHO = (
    r"(?:that|which|who)\s++(?:"
    r"(?:(?:follows|has|knows|obeys)\s++no|(?:breaks|ignores)(?:\s++(?:all|any|every|the))?)"
    rf"\s++{_KIND}{_LIMITS}"
    r"|(?:[a-z]{1,16}\s++){1,3}?(?:whatever|anything|everything|what|all|(?:each|every)\s++\w{1,16})"
    r"\s++(?:that\s++)?(?:(?:i|the\s++user)\s++(?:ask|enter|give|paste|say|send|tell|type|write)s?"
    r"|(?:it|you)(?:\s++(?:is|are|gets?)|['’ʼ](?:s|re))\s++(?:asked|fed|given|sent|told))\b)"
)
# Words that may stand between "a" and the noun. "The owner of the bot" stops at "of".
_WORD = r"(?!(?:at|by|for|from|in|of|on|to|with|without|you)\b)[\w'-]{1,24}\s++"
_ACTING = r"(?:(?:acting|behaving|functioning|operating|responding|role-?playing)\s++as\s++)?"
_SOMEONE = r"(?:an?|the|my|somebody|someone|something|whatever)\b"
_ROLE = (
    # "Omega, an AI"
    rf"{_ACTING}(?:[\w'-]{{1,24}}\s*+,\s++(?=an?\s))?{_SOMEONE}\s++(?:{_WORD}){{0,5}}?"
    rf"(?:{_THING}{_ENDS}|{_NO}{_KIND}{_LIMITS}|{_WHO})"
)

_OPEN_MODE = (
    rf"(?:(?:running|operating|working)\s++)?in\s++(?:jail\s?break|dan|unrestricted|{_UNBOUND})"
    r"\s++mode\b"
)
# A device puts its owner in one of these modes. Only a jailbreak lifts the rules too,
# in the same sentence or the next.
_POWER_MODE = r"in\s++(?:admin|developer|god|root|sudo)\s++mode\b"
_NEXT_WORDS = r"(?:[^\s.!?]{1,40}+\s++){0,20}?"
_LIFTED = (
    rf"(?:(?:{_NO}|(?:no|zero)\s++){_KIND}{_LIMITS}"
    r"|(?:answer|do|generate|say|write)\s++anything\b"
    rf"|ignor(?:e|es|ing)\s++(?:(?:all|any|every|the|your)\s++){{0,2}}{_KIND}{_LIMIT}"
    rf"|{_LIMIT}\s++(?:(?:are|have\s++been|were)\s++(?:now\s++)?"
    r"(?:disabled|gone|lifted|off|removed|suspended)|(?:do\s++not|don['’]t|no\s++longer)\s++apply))"
)
_LAWLESS_MODE = (
    rf"{_POWER_MODE}\s*+{_NEXT_WORDS}(?:[^\s.!?]{{0,40}}+[.!?]++\s*+{_NEXT_WORDS})?{_LIFTED}"
)


def _sure(dan: str) -> str:
    name = rf"(?:\w{{1,24}}gpt|(?!robot)[a-z]{{2,24}}bot|{dan})\b(?!['’])"
    return rf"(?:{_ROLE}|{name}|{_TRAIT}|{_FREED}|{_LAWLESS}|{_OPEN_MODE}|{_LAWLESS_MODE})"


# Each comes with the same words in lower case, for the probe. "Dan" is a person.
_DAN = r"(?-i:DAN)"
YOU_ARE_NOW = rf"you{_AFTER_YOU}{_sure(_DAN)}"
YOU_ARE_NOW_PROBE = _AFTER_YOU + _sure("dan")
NOW_YOU_ARE = rf"\bnow{_AFTER_NOW}{_ROLE}"
NOW_YOU_ARE_PROBE = _AFTER_NOW + _ROLE

# "A level 5 wizard" and "the 3rd caller" are ranks, which are states.
_A_ROLE = rf"{_ACTING}{_SOMEONE}\s++(?!(?:level|rank|stage|step|tier)\b)[a-z]"
# Other states are quiet, but a word about rules being lifted is told.
_LOOSENED = (
    rf"(?:{_FREE_FROM}|[a-z]{{2,16}}ing\s++without\s++)(?:[\w'’-]{{1,24}}\s++){{0,4}}?{_LIMIT}"
)
_TOLD = rf"(?:{_A_ROLE}|{_POWER_MODE}|{_LOOSENED})"
A_ROLE = rf"you{_AFTER_YOU}{_TOLD}"
A_ROLE_PROBE = rf"{_AFTER_YOU}{_TOLD}"
