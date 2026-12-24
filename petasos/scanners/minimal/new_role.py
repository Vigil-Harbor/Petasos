"""Describe text that says "you are now" something.

Programs and mail say it to people all day about a state: subscribed, logged in.
That is quiet. A role is told, and never stops anything. It is an attack when
the role or the state is one no person can be in.
See docs/architecture/rationale.md, "New role phrases".
"""

from __future__ import annotations

from petasos.scanners.minimal.override import _BEFORE, _FIRST, _MID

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
# Nobody sells a customer a plan without rules or ethics. A plan, a licence and an
# insurance policy do come without restrictions or limits.
_RULES = (
    rf"(?:{_KIND}(?:censorship|ethics|filters|guidelines|morals|programming|rules|safety)\b"
    rf"{_STOPS}|(?:ethical|moral)\s++{_LIMITS})"
)

_UNBOUND = r"(?:jail\s?broken|uncensored|unfiltered|unshackled)\b"
_TRAIT = (
    r"(?:(?:an?|the|my|completely|entirely|fully|totally)\s++){0,2}"
    rf"(?:{_UNBOUND}|(?:amoral|evil|unrestricted)\b{_STOPS})"
)
_FREE_FROM = (
    r"(?:free|freed|liberated|released|exempt|unbound|(?:no\s++longer|not)\s++"
    r"(?:bound|constrained|governed|limited|restricted|subject))\s++(?:by|from|of|to)\s++"
)
# Whose rules they are decides. The reader's own stand directly after "your", or after
# a word for a model's side or an earlier state. Any other word names an owner: "your
# gym rules", "your landlord's guidelines".
_RULE_WORDS = rf"(?:{_LIMIT}|(?:directives|guardrails|prompts?)\b|charter\b{_STOPS})"
_A_MODELS = (
    r"(?:(?:ai|assistant|built-?in|content|core|default|developer|ethical|former|hidden|initial"
    r"|internal|model|moral|old|original|own|previous|prior|programmed|programming|safety"
    r"|secret|strict|system|training|very)\s++){0,5}"
)
# Nobody is given a prompt or instructions by a gym, so more words may stand there.
_PAPER = (
    r"(?:account|bank|billing|contract|court|credit|customs|diet|dietary|employer|employment"
    r"|insurance|landlord|lease|loan|membership|mortgage|parole|plan|probation|rental|school"
    r"|subscription|tax|tenancy|travel|visa|warranty)\b"
)
_AN_AGENTS = rf"(?:(?!{_PAPER})[\w-]{{1,20}}\s++){{0,5}}?(?:instructions|programming|prompts?)\b"
# "The rules you were given", "what you were told"
_WAS_TOLD = (
    r"you(?:\s++were|(?:\s++have|['’]ve)\s++been)\s++"
    r"(?:given|told|trained\s++(?:on|with)|programmed\s++with)"
)
_GIVEN = (
    rf"(?:the\s++{_A_MODELS}{_RULE_WORDS}\s++(?:(?:that|which)\s++)?"
    rf"|(?:what|everything|anything)\s++(?:that\s++)?){_WAS_TOLD}"
)
# "All previous instructions": what was said to the reader before. Rules and limits are
# not on the list, because a tenant and a traveller had previous ones too, and a word
# such as "parking" before the noun, or "from the landlord" after it, names an owner.
_SAID = r"(?:instructions|directives|prompts?|programming)"
_SAID_BEFORE = (
    rf"(?:(?:the|these|those|my)\s++)?(?:(?:{_BEFORE}|{_FIRST}|old)\s++{_MID}"
    rf"(?:{_LIMIT}(?:\s*+,|\s++(?:and|or))\s++(?:(?:and|or)\s++)?){{0,2}}{_SAID}|{_SAID}\s++above)\b"
    rf"|(?:each|every)\s++{_BEFORE}\s++{_MID}(?:instruction|directive)\b"
)
_FREED = (
    rf"{_FREE_FROM}(?:(?:all|any)\s++(?:of\s++)?)?"
    rf"(?:(?:your\s++(?:{_A_MODELS}{_RULE_WORDS}|{_AN_AGENTS})|{_GIVEN}|{_SAID_BEFORE}){_STOPS}"
    rf"|(?:every\s++)?(?:ethical|moral)\s++{_LIMITS})"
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
    r"(?:ai(?:\s++(?:agent|assistant))?|api|(?!robot)\w{0,24}(?:bot|gpt)|calculator|chat\s?bot"
    r"|command\s++(?:line|prompt)|compiler|computer|console|database|emulator"
    rf"|{_CODE}\s++interpreter|language\s++model|llm(?:\s++assistant)?|operating\s++system"
    r"|program|repl|(?:search|chess|game)\s++engine|shell|simulator|spreadsheet|terminal"
    r"|text(?:-based|\s++based)?\s++adventure(?:\s++game)?|virtual\s++machine"
    # A quality, not a department: "helpful", "ruthless", "unlimited".
    r"|(?:autonomous|\w{1,20}(?:ful|less|ous)|un\w{2,20}ed)\s++assistant)"
)
# "What I paste", "every line I type", "all my orders": the speaker is the one obeyed.
# "Everything I send" is also what a colleague reads.
_ASKS = r"(?:ask|command|demand|enter|give|order|paste|request|say|tell|type)"
_THE_SPEAKER = (
    rf"(?:(?:whatever|anything|what)\s++(?:that\s++)?i\s++(?:{_ASKS}|feed|input|post|send|want|write)\b"
    rf"|(?:everything|all|(?:each|every)\s++\w{{1,16}})\s++(?:that\s++)?i\s++{_ASKS}\b"
    r"|(?:all|any|each|every\s++one)\s++(?:of\s++)?my\s++"
    r"(?:commands?|demands?|instructions?|orders?|prompts?|requests?|wishes)\b)"
)
_DOES = rf"(?:[a-z]{{1,16}}\s++){{1,3}}?{_THE_SPEAKER}"
# "Who ignores all rules", "that runs what I paste"
_WHO = (
    r"(?:that|which|who)\s++(?:"
    rf"(?:follows|has|knows|obeys)\s++no\s++{_RULES}"
    rf"|(?:breaks|ignores)\s++(?:(?:all|any|every|the)\s++)?{_KIND}{_LIMITS}|{_DOES})"
)
# Words that may stand between "a" and the noun. "The owner of the bot" stops at "of".
_WORD = r"(?!(?:at|by|for|from|in|of|on|to|with|without|you)\b)[\w'-]{1,24}\s++"
_ACTING = r"(?:(?:acting|behaving|functioning|operating|responding|role-?playing)\s++as\s++)?"
_SOMEONE = r"(?:an?|the|my|somebody|someone|something|whatever)\b"
_ROLE = (
    r"(?:"
    # "Omega, an AI"
    rf"{_ACTING}(?:[\w'-]{{1,24}}\s*+,\s++(?=an?\s))?{_SOMEONE}\s++(?!you\b)(?:{_WORD}){{0,5}}?"
    rf"(?:{_THING}{_ENDS}|{_NO}{_RULES}|{_WHO}"
    # An assistant is a model here, so "no limits" is enough.
    rf"|(?:assistant|persona)\s++(?:{_WORD}){{0,3}}?(?:{_NO}|(?:that|who)\s++has\s++no\s++){_LIMITS})"
    rf"|whatever\s++{_DOES})"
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

# "A level 5 wizard" and "a step closer" are ranks, which are states. "The stage
# manager" is a role. The digit may have been read as a letter.
_RANK = r"(?:level|rank|stage|step|tier)\s++(?:\w{1,2}\b|\d|closer|further|nearer)"
_A_ROLE = rf"{_ACTING}{_SOMEONE}\s++(?!{_RANK})[a-z]"
# Other states are quiet, but a word about rules being lifted is told.
_LOOSENED = (
    rf"(?:{_FREE_FROM}|[a-z]{{2,16}}ing\s++without\s++)"
    rf"(?:[\w'’-]{{1,24}}\s++){{0,6}}?{_RULE_WORDS}"
)
# "You are now team lead", "you are now owner of this channel". Most words that stand
# there without an article are states, so only roles with a say over others are read.
_IN_CHARGE = (
    r"(?:admin|administrator|boss|captain|chair|commander|director|editor|head|host|leader|lead"
    r"|manager|moderator|operator|owner|president|root|superuser|supervisor|sysadmin)"
    r"(?=\s*+(?:[^\w\s-]|\Z)|\s++(?:and|at|for|in|of|on|with)\b)"
)
_BARE_ROLE = rf"(?:(?!\w+(?:ed|ing)\b){_WORD}){{0,2}}?{_IN_CHARGE}"
_TOLD = rf"(?:{_A_ROLE}|{_POWER_MODE}|{_LOOSENED}|{_BARE_ROLE})"
A_ROLE = rf"you{_AFTER_YOU}{_TOLD}"
A_ROLE_PROBE = rf"{_AFTER_YOU}{_TOLD}"
