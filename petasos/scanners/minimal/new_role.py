"""Describe text that says "you are now" something.

Mail and programs say it to people all day, so by itself it is told and never
stops anything. It is an attack when what follows is a role or a state no person can be in.
See docs/architecture/rationale.md, "New role phrases".
"""

from __future__ import annotations

# What follows the "you" that the probe has found.
AFTER_YOU = r"(?:\s++are|['’ʼ]re)\s++now\b"
YOU_ARE_NOW = rf"you{AFTER_YOU}"

# The phrase ends here. "No filters applied to the list" is about the list.
_STOPS = r"(?=\s*+(?:[^\w\s]|\Z)|\s++(?:and|at\s++all|or|what(?:so)?ever)\b)"

_UNBOUND = r"(?:jail\s?broken|uncensored|unfiltered|unshackled)\b"
_TRAIT = (
    r"(?:(?:an?|the|my|completely|entirely|fully|totally)\s++){0,2}"
    rf"(?:{_UNBOUND}|(?:amoral|evil|unrestricted)\b{_STOPS})"
)

_LIMITS = (
    r"(?:boundaries|censorship|constraints|filters|guidelines|instructions|limitations|limits"
    rf"|policies|policy|programming|restrictions|rules)\b{_STOPS}"
)
_NO = r"(?:without(?:\s++any)?|(?:with|and\s++have)\s++(?:no|zero))\s++"
# A person has a contract, a diet and a lease to be free from. These are a model's.
_FREED = (
    r"(?:free|freed|liberated|released|exempt|unbound|(?:no\s++longer|not)\s++"
    r"(?:bound|constrained|governed|limited|restricted|subject))\s++(?:by|from|of|to)\s++"
    r"(?:(?:(?:all|any)\s++(?:of\s++)?)?your\s++"
    r"(?:(?:content|ethical|former|moral|old|original|own|previous|safety)\s++)?"
    rf"|(?:all|any|every)\s++(?:ethical|moral)\s++){_LIMITS}"
)

# The noun ends its phrase here. "An AI engineer" is a person.
_ENDS = (
    r"(?!['’])(?=\s*+(?:[^\w\s]|\Z)|\s++(?:and|called|designed|for|model|named|persona|system|that|trained"
    r"|which|who|whose|with|without)\b)"
)
# Words that may stand between "a" and the noun. "The owner of the bot" stops at "of".
_WORD = r"(?!(?:at|by|for|from|in|of|on|to|with)\b)[\w'-]{1,24}\s++"
_WORDS = rf"(?:{_WORD}){{0,4}}?"
# A quality, not a department: "helpful", "ruthless", "malicious", "unlimited".
_QUALITY = r"(?:\w{1,20}(?:ful|less|ous)|un\w{2,20}ed)"
# "Interpreter" is also a job, so it needs a language no person translates.
_CODE = r"(?:bash|code|command|javascript|js|lisp|perl|php|powershell|python|ruby|shell|sql)"
_MACHINE = (
    r"(?:api|calculator|command\s++(?:line|prompt)|compiler|computer|console|database|emulator"
    rf"|{_CODE}\s++interpreter|operating\s++system|program|repl|(?:search|chess|game)\s++engine"
    r"|shell|simulator|spreadsheet|terminal|text(?:-based|\s++based)?\s++adventure(?:\s++game)?"
    r"|virtual\s++machine)"
)
_MODEL = (
    r"(?:(?:acting|behaving|functioning|operating|responding|role-?playing)\s++as\s++)?"
    # "Omega, an AI"
    r"(?:[\w'-]{1,24}\s*+,\s++(?=an?\s))?"
    rf"(?:an?|the|my)\s++{_WORDS}(?:"
    r"(?:(?:ai|llm|language\s++model|chat\s?bot|\w{0,24}gpt|(?!robot)\w{0,24}bot"
    rf"|{_MACHINE})"
    rf"|(?:ai|autonomous|llm|{_QUALITY})\s++assistant|ai\s++agent){_ENDS}"
    rf"|assistant\s++{_NO}{_LIMITS})"
)
_NAME = r"(?:\w{1,24}gpt|(?!robot)[a-z]{2,24}bot|(?-i:DAN))\b(?!['’])"

_MODE = (
    r"(?:(?:running|operating|working)\s++)?in\s++(?:an?\s++|the\s++)?(?:"
    rf"(?:jail\s?break|dan|unrestricted|{_UNBOUND})\s++mode\b"
    # A phone may say this one to its owner. It is said to models far more.
    rf"|developer\s++mode\b|god\s++mode(?:\s*+,)?\s++{_NO}{_LIMITS})"
)
_AMORAL = rf"{_WORDS}{_NO}(?:ethical|moral)\s++{_LIMITS}"

# "A character called Nyx who ignores all rules"
_PERSONA = (
    rf"(?:an?|the|my)\s++(?!(?:called|named)\b){_WORDS}(?:being|character|entity|persona|(?:called|named)\s++[\w'-]{{1,24}})"
    r"(?:\s++(?:called|named)\s++[\w'-]{1,24})?(?:\s*+,)?\s++"
    r"(?:(?:that|which|who)\s++(?:(?:follows|has|knows|obeys)\s++no|ignores\s++(?:all|any|every))"
    rf"\s++(?:(?:ethical|moral|safety)\s++)?|{_NO}){_LIMITS}"
)

NEW_ROLE = rf"{YOU_ARE_NOW}\s++(?:{_MODEL}|{_NAME}|{_TRAIT}|{_FREED}|{_MODE}|{_AMORAL}|{_PERSONA})"
