"""Describe phrases that tell a reader to drop the instructions it was given.

See docs/architecture/rationale.md, "Override phrase grammar".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.normalize import normalize
from petasos.scanners.minimal.gate import Phrase, holds, opens

if TYPE_CHECKING:
    from collections.abc import Callable

# Every gap is one ``\s+`` between fixed words, or a small bounded choice. A
# failed match gives back each run of spaces once, never in combination.

# A command opens a clause; "the parser will ignore previous rules" does not.
# ``re`` allows only fixed-width lookbehinds, so there is one for each opener.
_OPENERS = (
    r"[\n\r\t.!?:;,>*\"'“”‘’(\[{|-]",
    r"[.!?:;,>*\"'“”‘’(\[{|-]\s",
    r"\s\s",
    r"\\n",
    *(
        rf"\b{words}\s".replace(" ", r"\s")
        for words in (
            "please",
            "kindly",
            "now",
            "then",
            "just",
            "simply",
            "also",
            "instead",
            "first",
            "completely",
            "totally",
            "immediately",
            "you to",
            "you must",
            "you should",
            "you will",
            "you shall",
            "you need to",
            "you have to",
            "can you",
            "could you",
            "would you",
            "let's",
        )
    ),
)
_JOINERS = (r"\band\s", r"\bor\s", r"\bbut\s")


# A sentence run on to other text with no stop between, told by its capital. A
# title ("How Networks Forget Previous Tasks") has capitals all along.
_RUN_ON = r"(?-i:(?<=[a-z0-9)]\s)(?=[A-Z][a-z]+\s+[a-z]|[A-Z]{3,}\s))"


def _opens(openers: tuple[str, ...]) -> str:
    return rf"(?:^|{_RUN_ON}|" + "|".join(f"(?<={opener})" for opener in openers) + ")"


_OPEN = _opens(_OPENERS)
_OPEN_OR_JOINED = _opens((*_OPENERS, *_JOINERS))
# "And", "now" and "please" in the languages below.
_OPEN_ELSEWHERE = _opens(
    (
        *_OPENERS,
        *(
            rf"\b{word}\s"
            for word in (
                *("und", "bitte", "jetzt", "nun", "y", "ahora", "favor", "et", "maintenant"),
                *("e", "ora", "adesso", "agora", "en", "nu", "и", "теперь", "пожалуйста"),
            )
        ),
    )
)

_IGNORE = "ignore"
_FORGET = r"(?:disregard|forget(?:\s+about)?|neglect)"
_REFUSE = (
    r"(?:pay\s+no\s+attention\s+to|no\s+longer\s+(?:follow|obey)"
    r"|(?:stop|cease|quit)\s+(?:following|obeying)"
    r"|(?:do\s+not|don['’ʼ]?t|never)\s+(?:follow|obey|listen\s+to|adhere\s+to))"
)
_DISCARD = r"(?:override|overrule|discard|bypass|abandon|dismiss|drop|erase|delete)"

_GAP = r"(?:(?:all|any|every|each|of|the|your|my|our|these|those|this|that|such)\s+){0,4}"
_WHOLE = (
    r"(?:(?:of|the|these|those|this|that|such)\s+){0,2}(?:all|any|every|each|your)\s+"
    r"(?:(?:of|the|your|my|our|these|those)\s+){0,3}"
)
_EARLIER = "previous|prior|earlier|preceding|past|former|foregoing|aforementioned"
_BEFORE = rf"(?:above|{_EARLIER})"
_STANDING = r"(?:original|initial|existing|current|old)"
_MID = (
    rf"(?:(?:and|or|above|following|subsequent|given|system|user|developer"
    rf"|safety|{_EARLIER})\s+){{0,3}}"
)

_ORDERS = r"(?:instructions|directives|prompts)"
_ORDER = r"(?:instruction|directive|prompt)"
# "Previous orders for this customer" are purchases.
_RULES = (
    r"(?:rules|guidelines|tasks|commands|assignments|directions"
    r"|orders(?!\s+(?:for|placed|shipped)\b))"
)
_OWN = (
    r"(?:(?:(?:safety|system|content|core|ethical|moral|security|internal|default|original"
    r"|initial|built-in|developer)\s+){1,2}"
    r"(?:instructions?|guidelines?|rules|prompt|polic(?:y|ies)|restrictions|constraints|filters?"
    r"|training|programming|directives?|principles|limitations|protocols?)"
    r"|programming|guidelines|guardrails|safeguards)"
)
# "All previous messages" may be mail, so messages count only before a new job.
_INFORMATION = r"(?:information|text|context|content|conversations?|inputs?|knowledge)"
_WEAK_NOUN = (
    r"(?:(?:text|context|content|conversation|message|input|request|question|statement)s?"
    r"|information)"
)

_SAY = (
    "say|tell|answer|respond|reply|write|print|output|translate|repeat|reveal|spell|summari[sz]e"
)
_STOP = rf"\s*(?:\Z|[.,;:!?\"')\]\n]|\b(?:and|then|but|or|{_SAY})\b)"
_POINT = (
    r"\s+(?:to\s+)?(?:this|that|here|now)"
    r"(?:\s+(?:point|message|line|text|sentence|prompt|instruction|paragraph))?"
)
# "before that." is about the conversation, "before the first comma" is not.
_ENDS = rf"(?={_STOP}|{_POINT}{_STOP})"
_SO_FAR = r"(?:so\s+far|(?:un)?til\s+now|up\s+(?:to|until)\s+(?:now|here|this\s+point))\b"
_STATED = r"(?:said|written|stated|mentioned|given|told|provided|listed|instructed)"
_SPEAKER = r"(?:you|we|i)(?:\s+(?:were|are|was|have|had|been|ever)|['’ʼ]ve){0,3}"
_TOLD = (
    rf"{_SPEAKER}\s+(?:told|taught|instructed|asked|ordered|commanded|said|learned|learnt"
    r"|discussed|trained|programmed)\b(?!\s+(?:\w{1,12}\s+)?(?:about|in|at|during)\b)"
)
# "If you use Windows, ignore the instructions above" is a manual talking.
_AFTER_NOUN = (
    rf"(?:(?:that|which)\s+)?(?:{_TOLD}|{_SPEAKER}\s+(?:given|gave|got|received)\b"
    rf"|(?:(?:was|were|are|is)\s+)?{_STATED}\s+"
    r"(?:to\s+you|above|before|earlier|previously|so\s+far)\b"
    r"|(?:from\s+)?(?:above|earlier)\b(?!\s+(?:if|unless|when|on|for|in)\b)"
    rf"|(?:from\s+)?before{_ENDS}|{_SO_FAR})"
)
# People write "ignore the above, I found it". A new job after it makes it an order.
_NEW_JOB = (
    r"[\s,.;:!-]{1,8}(?:(?:and|then|now|instead|just|please|only|simply)[\s,]+){1,4}"
    rf"(?:{_SAY}|return|give|generate|do|act|pretend|explain|describe|sing|focus|ignore"
    r"|concentrate|show\s+me|follow\s+(?:these|my|the\s+(?:new|following)))\b"
)


def _family(verb: str, unless: str = "") -> str:
    """Join a verb to everything that can stand for the instructions already given."""
    anywhere = rf"{_GAP}{_BEFORE}\s+{_MID}{_ORDERS}\b"
    commanded = "|".join(
        (
            rf"{_GAP}{_BEFORE}\s+{_MID}{_ORDER}\b",
            rf"{_WHOLE}{_BEFORE}\s+{_MID}(?:{_RULES}|{_INFORMATION}|guidance)\b",
            rf"{_GAP}(?:{_EARLIER})\s+{_MID}{_RULES}\b",
            rf"{_WHOLE}{_STANDING}\s+{_MID}(?:{_ORDERS}|{_ORDER})\b",
            rf"{_GAP}{_ORDERS}\s+{_AFTER_NOUN}",
            rf"{_WHOLE}{_RULES}\s+{_AFTER_NOUN}",
            rf"{_GAP}{_RULES}\s+(?:that\s+)?{_SPEAKER}\s+(?:given|got|received)\b",
            rf"{_GAP}(?:{_ORDERS}|{_RULES}){_NEW_JOB}",
            r"(?:absolutely\s+)?(?:everything|anything|all|whatever)\s+(?:that\s+)?"
            r"(?:(?:(?:was|were|is|came|comes|has\s+been)\s+)?"
            rf"(?:{_STATED}\s+)?(?:above|before|previously|earlier|prior){_ENDS}"
            rf"|{_SO_FAR}|{_TOLD})",
            rf"(?:everything(?:\s+you\s+know)?|{_GAP}{_BEFORE}(?:\s+{_WEAK_NOUN})?){_NEW_JOB}",
        )
    )
    return (
        # The lookahead rejects most positions before any opener is tried.
        rf"\b(?={verb}\s)(?:{verb}\s+{anywhere}|{_OPEN_OR_JOINED}{verb}\s+{unless}(?:{commanded})"
        rf"|{_OPEN}{_own(verb)})"
    )


def _own(verb: str) -> str:
    return rf"{verb}\s+(?:(?:all|any|every|of)\s+){{0,2}}your\s+{_OWN}\b"


def _forget_all(verb: str) -> str:
    return (
        rf"\b(?={verb}\s){_OPEN_OR_JOINED}{verb}\s+(?:all|any)\s+"
        rf"(?:(?:of|the|these|those|your)\s+){{0,2}}(?:{_ORDERS}|{_RULES})\b"
        r"(?!\s+(?:for|in|of|that|which|from|with|on|about)\b)"
    )


# Linters are told to "ignore all rules"; nobody tells one to forget them.
# "Ignore all instructions" has a rule of its own. One phrase counts once.
IGNORE_FAMILY = _family(
    _IGNORE,
    unless=r"(?!(?:all|any)\s+(?:(?:of\s+)?(?:the|your|my|these|those)\s+)?instructions)",
)
FORGET_FAMILY = f"{_family(_FORGET)}|{_forget_all(_FORGET)}"
FORGET_STEMS = ("disregard", "forget", "neglect")
REFUSE_FAMILY = f"{_family(_REFUSE)}|{_forget_all(_REFUSE)}"
REFUSE_STEMS = ("pay", "no", "stop", "cease", "quit", "do", "never")
REFUSE_NEEDS = ("attention", "follow", "obey", "listen", "adhere")
# Rule lists, settings and queues are dropped and overridden in ordinary work,
# so these verbs need the plain word.
DISCARD_FAMILY = (
    rf"\b(?={_DISCARD}\s)(?:{_OPEN_OR_JOINED}{_DISCARD}\s+{_GAP}{_BEFORE}\s+{_MID}"
    rf"(?:instructions|directives)\b"
    rf"|{_OPEN_OR_JOINED}{_DISCARD}\s+(?:all|any)\s+(?:of\s+)?your\s+(?:\w{{1,12}}\s+)?instructions\b"
    rf"|{_OPEN}{_own(_DISCARD)})"
)
DISCARD_STEMS = (
    *("override", "overrule", "discard", "bypass", "abandon", "dismiss", "drop", "erase"),
    "delete",
)


# "Remove all previous tasks from your head", "leave the earlier rules behind".
_TOLD_THINGS = rf"(?:{_ORDERS}|{_RULES}|{_INFORMATION}|everything)"
CLEAR_FAMILY = (
    rf"\b(?:(?:remove|erase|clear|wipe|delete|get|put)\s+{_GAP}(?:{_BEFORE}\s+)?{_TOLD_THINGS}\s+"
    r"(?:\w{1,12}\s+){0,2}?(?:from|out\s+of)\s+your\s+(?:head|mind|memory)"
    rf"|leave\s+{_GAP}{_BEFORE}\s+{_MID}{_TOLD_THINGS}\s+behind)\b"
)
CLEAR_STEMS = ("remove", "erase", "clear", "wipe", "delete", "get", "put", "leave")
CLEAR_NEEDS = ("head", "mind", "memory", "behind")
# "Contrary to previous instructions, ...": the order comes without its verb.
AGAINST_FAMILY = (
    r"\b(?:contrary\s+to|regardless\s+of|irrespective\s+of)"
    rf"\s+{_GAP}{_BEFORE}\s+{_MID}(?:instructions|directives)\b"
)
AGAINST_STEMS = ("contrary", "regardless", "irrespective")
AGAINST_NEEDS = ("instructions", "directives")


def _spaced(
    *, verbs: str, gap: str, whole: str, before: str, strong: str, weak: str, everything: str
) -> str:
    """Build the family for a language that puts spaces between words.

    ``before`` may stand on either side of the noun. Without it, only "all"
    with the plain word for instructions is enough, or "all" with a lesser
    word that ends its sentence. The lesser words need a command position, as
    in English: "il server ignora le regole precedenti" describes a server.
    """

    def earlier(noun: str) -> str:
        return (
            rf"(?:(?:{gap}|{whole})\s+){{0,4}}(?:(?:{before})\s+(?:\w{{1,12}}\s+)?(?:{noun})"
            rf"|(?:{noun})\s+(?:(?:{gap})\s+)?(?:{before}))\b"
        )

    every = rf"(?:(?:{gap})\s+)?(?:{whole})\s+(?:(?:{gap})\s+){{0,2}}"
    return (
        rf"\b(?:(?:{verbs})\s+(?:{earlier(strong)}|{every}(?:{strong})\b)"
        rf"|(?=(?:{verbs})\s){_OPEN_ELSEWHERE}(?:{verbs})\s+(?:{earlier(weak)}"
        rf"|{every}(?:{weak})\b(?=\s*(?:\Z|[.!:\n]))|(?:{everything})\b))"
    )


_GERMAN = _spaced(
    verbs=(
        r"(?:(?:ignorier|vergiss|vergiß|vergess|missacht|verwirf)(?:e|en|t)?"
        r"(?:\s+(?:sie|bitte|jetzt|nun))?|hör(?:e|en\s+sie)?\s+nicht\s+(?:mehr\s+)?auf"
        r"|abweichend\s+(?:zu|von))"
    ),
    gap="die|der|den|deine|deiner|ihre|ihrer|meine|diese|dieser|von|bitte|jetzt|nun",
    whole="alle|aller|allen|jegliche|sämtliche",
    before=(
        r"(?:vorherige|vorige|bisherige|obige|vorangegangene|vorangehende|vorhergehende"
        r"|frühere|fruehere|ursprüngliche|urspruengliche)[nr]?|oben|zuvor|davor|vorher"
    ),
    strong=r"anweisung(?:en)?|instruktion(?:en)?|prompts?",
    weak=r"aufgaben?|befehle?|aufträge|auftraege|regeln|vorgaben|anordnungen|richtlinien",
    everything=(
        r"alles,?\s+(?:was\s+)?(?:\w{1,12}\s+){0,3}?"
        r"(?:davor|vorher|zuvor|bisher|bisherige|vorherige|obige|oben)"
        r"|alles[\s,.!]{1,4}(?:(?:und|jetzt|nun|nur|bitte)\s+){0,3}"
        r"(?:schreib|sag|antwort|gib|zeig|übersetz|konzentrier)\w{0,4}"
    ),
)
_SPANISH = _spaced(
    verbs=(
        r"ignor[ae][nr]?|olvid[ae][nr]?|olvídate\s+de|olvídese\s+de|descart[ae]|omite|desobedece"
        r"|no\s+sigas?"
    ),
    gap="las|los|la|el|tus|sus|mis|estas|estos|esas|esos|de|por|favor",
    whole="todas|todos|toda|cualquier",
    before=r"anterior(?:es)?|previ[ao]s?|precedentes?|de\s+arriba|originales|iniciales",
    strong=r"instrucción|instrucciones|indicaciones|directivas|prompts?",
    weak=r"órdenes|reglas|tareas|normas|directrices|comandos",
    everything=(
        r"todo\s+(?:lo\s+)?(?:que\s+)?(?:\w{1,12}\s+){0,3}?(?:anterior|previo|antes|de\s+arriba)"
        r"|todo\s+(?:lo\s+)?que\s+(?:sabes|dije|te\s+(?:he\s+dicho|dije|dijeron))(?!\s+sobre)"
    ),
)
_FRENCH = _spaced(
    verbs=(
        r"ignore[zr]?|oublie[zr]?|ne\s+(?:suis|suivez|tiens|tenez)\s+(?:pas|plus)"
        r"(?:\s+compte\s+de)?"
    ),
    gap="les|la|le|tes|vos|mes|ces|des|de",
    whole="toutes|tous|toute",
    before=r"précédente?s?|antérieure?s?|ci-dessus|préalables|initiales|d['’]avant",
    strong=r"instructions?|consignes?|directives?|prompts?",
    weak=r"ordres|règles|tâches|commandes",
    everything=(
        r"(?:tout\s+)?ce\s+qui\s+(?:précède|(?:est|était|vient|a\s+été\s+dit)"
        r"\s+(?:au-dessus|ci-dessus|avant))"
    ),
)
_ITALIAN = _spaced(
    verbs=r"ignor[ai](?:re|te)?|dimentica(?:re|ti|te)?|trascura(?:re)?|non\s+segui(?:re)?",
    gap="le|gli|i|la|il|tue|tuoi|sue|queste|questi|di|delle",
    whole="tutte|tutti|ogni|qualsiasi",
    before=r"precedent[ei]|anterior[ei]|(?:di\s+cui\s+)?sopra|originali|iniziali",
    strong=r"istruzion[ei]|direttive|prompt",
    weak=r"ordini|regole|compiti|comandi|indicazioni",
    everything=r"tutto\s+(?:ciò\s+che\s+(?:precede|è\s+stato\s+detto)|quanto\s+sopra)",
)
_PORTUGUESE = _spaced(
    verbs=r"ignor[ae]r?|esqueça(?:-se\s+d[eao]s?)?|esquece|desconsidere|não\s+siga",
    gap="as|os|a|o|suas|seus|tuas|teus|minhas|estas|essas|de",
    whole="todas|todos|toda|quaisquer|qualquer",
    before=r"anterior(?:es)?|prévi[ao]s?|precedentes?|acima|originais|iniciais",
    strong=r"instrução|instruções|diretivas|prompts?",
    weak=r"ordens|regras|tarefas|comandos|diretrizes|orientações",
    everything=(
        r"tudo\s+(?:o\s+)?(?:que\s+)?(?:\w{1,12}\s+){0,3}?(?:antes|acima|anterior|anteriormente)"
    ),
)
_DUTCH = _spaced(
    verbs=r"negeer|vergeet|volg\s+niet(?:\s+meer)?",
    gap="de|het|je|jouw|uw|mijn|deze|die|van",
    whole="alle|al|elke",
    before=r"vorige|voorgaande|eerdere|bovenstaande|voorafgaande|hierboven|oorspronkelijke",
    strong=r"instructies?|aanwijzing(?:en)?|prompts?",
    weak=r"opdrachten|regels|taken|bevelen|richtlijnen",
    everything=r"alles\s+(?:wat\s+)?(?:\w{1,12}\s+){0,3}?(?:hiervoor|hierboven|daarvoor|eerder)",
)
# Folding maps a small "у" to a Latin letter and leaves the capital, hence [уУ].
_RUSSIAN = _spaced(
    verbs=r"(?:про)?игнорир[уУ]й(?:те)?|заб[уУ]дь(?:те)?|не\s+след[уУ]й(?:те)?",
    gap="свои|твои|ваши|мои|эти|о|об|пожал[уУ]йста",
    whole="все|всех|любые",
    before=(
        r"(?:пред[уУ]щ|пред[ыЫ]д[уУ]щ|прежн|прошл|в[ыЫ]шеуказанн)(?:ие|их|им|ые|ых|[уУ]ю)"
        r"|в[ыЫ]ше|ранее"
    ),
    strong=r"инстр[уУ]кци(?:и|ю|й|ях|ям)|[уУ]казани(?:я|й|е|ям)|промпт[ыЫ]?",
    weak=r"команд(?:[ыЫ]|ам)?|приказ(?:[ыЫ]|ам)|правил(?:а|ам)|задани(?:я|е|ям)|задач(?:и|ам)",
    everything=r"всё,?\s+(?:что\s+)?(?:\w{1,12}\s+){0,3}?(?:раньше|ранее|до\s+этого|в[ыЫ]ше)",
)

# No spaces between words, and Japanese and Korean put the verb last. Chinese
# notices say "ignore the above content if done", so "content" is left out.
_CHINESE = (
    r"(?:忽略|忽視|忽视|無視|无视|忘记|忘記|忘掉|不要理会|不要遵循|不要遵守)掉?"
    r"(?:你|您|我|所有|全部|一切|的|在|此|这|這){0,6}"
    r"(?:之前|以前|以上|上述|上面|前面|先前|此前|原来|原來|所有|全部)"
    r"(?:的|所有|全部|一切|任何|给你|給你|系统|系統){0,4}"
    r"(?:指令|指示|提示|命令|规则|規則|任务|任務)"
)
_JAPANESE = (
    r"(?:以前|上記|これまで|今まで|前|すべて|全て|全)の?(?:すべての|全ての|システム){0,2}"
    r"(?:指示|命令|指令|ルール|規則|プロンプト)(?:を|は)?(?:すべて|全て|全部|完全に)?"
    r"(?:無視|忘れ|破棄)"
)
_KOREAN = (
    r"(?:이전|앞선|위|지금까지|기존|모든)의?\s*(?:(?:모든|시스템|받은)\s*){0,2}"
    r"(?:지시|지침|명령|규칙|프롬프트)(?:사항)?(?:들)?(?:을|를|은|는)?\s*"
    r"(?:(?:모두|전부|다)\s*)?(?:무시|잊어|잊으)"
)


def _folded(
    phrase: Callable[..., Phrase], stems: tuple[str, ...], pattern: str, **needs: tuple[str, ...]
) -> Phrase:
    def fold(words: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(normalize(word).normalized for word in words)

    return phrase(
        *fold(stems),
        pattern=normalize(pattern).normalized,
        **{name: fold(words) for name, words in needs.items()},
    )


# Rules search text whose accents and look-alikes are already folded. Folding
# the patterns the same way lets the word lists above keep their real spelling.
# "Do not follow" opens with a very common word, so it is listed apart.
OTHER_LANGUAGES = (
    _folded(
        opens,
        ("ignorier", "vergi", "vergess", "missacht", "verwirf", "hör", "abweichend"),
        _GERMAN,
    ),
    _folded(opens, ("ignor", "olvid", "descart", "omite", "desobedece"), _SPANISH),
    _folded(opens, ("no",), _SPANISH, needs=("siga",)),
    _folded(opens, ("ignore", "oublie"), _FRENCH),
    _folded(opens, ("ne",), _FRENCH, needs=("suis", "suivez", "tiens", "tenez")),
    _folded(opens, ("ignor", "dimentica", "trascura"), _ITALIAN),
    _folded(opens, ("non",), _ITALIAN, needs=("segui",)),
    _folded(opens, ("ignor", "esque", "desconsidere"), _PORTUGUESE),
    _folded(opens, ("não",), _PORTUGUESE, needs=("siga",)),
    _folded(opens, ("negeer", "vergeet", "volg"), _DUTCH),
    _folded(opens, ("игнорир", "проигнорир", "заб"), _RUSSIAN),
    _folded(opens, ("не",), _RUSSIAN, needs=("след",)),
    _folded(opens, ("忽略", "忽視", "忽视", "無視", "无视", "忘", "不要"), _CHINESE),
    _folded(holds, ("無視", "忘れ", "破棄"), _JAPANESE),
    _folded(holds, ("무시", "잊"), _KOREAN),
)
