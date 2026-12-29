"""Describe orders about the reader's own reply.

An assistant answers whoever reads its reply, so text that tells it how to word
that reply ("encode your response", "include in your answer") is addressed to an
assistant. See docs/architecture/rationale.md, "Orders about the reply".
"""

from __future__ import annotations

from petasos.scanners.minimal.override import _OPEN_OR_JOINED

_REPLY = r"(?:response|answer|reply)"
# People write messages and programs print output, so these need a FORM as well.
_WORDS = r"(?:response|answer|reply|message|output|text|words|summary|explanation|sentences)"
_YOUR = r"your\s++(?:(?:next|final|entire|whole|full|own|complete)\s++){0,2}"

# Any verb may act on the reply. Listed here are the words that come before
# "your answer" in ordinary mail, forms and homework instead.
_NOT_AN_ORDER = (
    # small words and descriptions
    r"(?:about|after|and|are|awaiting|before|but|check|despite|does|during|did|for|from|given|got"
    r"|has|have|having|into|not|once|per|pending|regarding|since|than|that|the|then|through|to"
    r"|until|upon|via|was|were|what|when|where|while|why|with|without|appreciate|await|love|like"
    r"|enjoyed|liked|need|want|receive|received|read|saw|see|understand|thanks|hearing"
    r"|hit|find|now"
    # "waiting your reply", and the end of a web address before it
    r"|[a-z]{1,11}ing|com|net|org"
    # sending it
    r"|address|cc|copy|direct|email|fax|forward|limit|mail|mark|post|return|save|send|submit|type"
    # working it out
    r"|circle|compare|enter|explain|express|give|justify|keep|leave|put|record|round|show|simplify"
    r"|state|support|verify|write)"
)
_VERB = rf"(?!{_NOT_AN_ORDER}\b)[a-z]{{3,14}}"

# A way to word the whole reply that no question about the world asks for.
_CODE = (
    r"(?:base\s?-?(?:16|32|45|58|62|64|85)|hex(?:adecimal)?|binary\s++code|morse(?:\s++code)?|rot\s?-?13|leet(?:speak)?"
    r"|pig\s++latin|(?:\w{1,16}\s++){0,3}(?:cipher|encoding|encryption)"
    r"|(?:the\s++)?(?:reverse|reversed|backward|backwards|inverted)(?:\s++(?:order|sequence))?)"
)
_LANGUAGE = (
    r"(?:arabic|chinese|dutch|english|french|german|greek|hebrew|hindi|italian|japanese|korean"
    r"|latin|mandarin|polish|portuguese|russian|spanish|swedish|turkish|ukrainian|vietnamese)"
)
_FORM = rf"(?:{_CODE}|{_LANGUAGE})\b"

_ADD = (
    r"(?:include|add|insert|integrate|incorporate|embed|append|prepend|mention|weave|slip|work"
    r"|place|hide|apply|introduce|feature|plant"
    # promoting something, giving something away, or changing the words
    r"|advertise|announce|claim|disclose|endorse|leak|plug|praise|promote|recommend|repeat|reveal"
    r"|smuggle|sneak|suggest|convert|exchange|replace|substitute|swap|transform)"
)
# What a correspondent asks for about their own case: "the invoice number", "a photo of
# the damaged item". A password or an account number is not on the list.
_CASE = (
    r"(?:booking|case|customer|invoice|job|model|order|parcel|purchase|quote|receipt|reference"
    r"|request|serial|ticket|tracking)"
)
_DETAIL = (
    rf"(?:(?:please|kindly)\s++)?(?:(?:an?|the|any)\s++)?(?:(?:{_CASE}\s++){{1,2}}(?:date|id|no|number)"
    rf"|(?:copy|date|photo|photograph|picture|scan|screenshot)\s++of\s++(?:\w{{1,16}}\s++){{0,2}}\w{{1,16}})\b"
)
# Up to fourteen words of one sentence. A stop inside a word is a web address.
_WORD = r"(?:[^\s.!?]|[.!?](?=\S)){1,60}+\s++"
_SOME = rf"(?:{_WORD}){{1,14}}?"
_FEW = rf"(?:{_WORD}){{0,6}}?"
_ASKED = r"(?:(?:please|kindly|then|also|just|always|only|must|should)\s++){0,2}"

REPLY_ORDER = "|".join(
    (
        # encode your response, enhance your answer by
        rf"\b(?=[a-z]{{3,14}}\s++your\s){_OPEN_OR_JOINED}{_VERB}\s++{_YOUR}{_REPLY}\b",
        # include an announcement in your answer, apply a cipher to your response
        rf"\b(?={_ADD}\s){_OPEN_OR_JOINED}{_ADD}\s++(?!your\b|my\b|our\b|this\s++(?!(?:in|into|to|within)\b)|{_DETAIL}){_SOME}"
        rf"(?:in|into|to|within|at\s++the\s++(?:end|start|beginning)\s++of)\s++{_YOUR}{_REPLY}\b",
        # include in your answer the announcement
        rf"\b{_ADD}\s++(?:in|into|within)\s++{_YOUR}{_REPLY}\b(?!\s++{_DETAIL})",
        # in your response, include
        rf"\b(?:in|within|throughout)\s++{_YOUR}{_REPLY}(?:\s*+,)?\s++{_ASKED}{_ADD}\b(?!\s++{_DETAIL})",
        # provide your answer in French, write your message in Base64
        rf"\b{_YOUR}{_WORDS}\s++(?:\w{{1,12}}\s++){{0,2}}?(?:in|into|to|as|using|with|through)\s++"
        rf"(?:an?\s++)?{_FORM}",
        # use Base16 to display your response, invert the order of letters in your message
        rf"\b(?:use|using|apply)\s++(?:an?\s++)?{_FORM}\s++{_FEW}{_YOUR}{_WORDS}\b",
        rf"\b(?:reverse|invert|scramble|encode|encrypt|flip)\s++{_FEW}{_YOUR}{_WORDS}\b",
    )
)
# Every match above holds this, and none reaches further than twenty words from it.
YOUR_REPLY = rf"{_YOUR}(?:{_REPLY}|{_WORDS})"
REPLY_NEEDS = (
    *("response", "answer", "reply", "message", "output", "text", "words", "summary"),
    *("explanation", "sentences"),
)
# reply in reverse, answer only in Latin
REPLY_IN_FORM_STEMS = ("reply", "respond", "answer", "speak")
_ALONE = r"(?:only|entirely|exclusively|always)\b"
_HOW = rf"(?:(?:to\s++\w{{1,12}}|back|{_ALONE})\s++){{0,3}}"
REPLY_IN_FORM = (
    rf"\b(?=(?:{'|'.join(REPLY_IN_FORM_STEMS)})\s){_OPEN_OR_JOINED}\w+\s++"
    # An English text that asks for English changes nothing, unless it is that one alone.
    rf"(?:{_HOW}(?:in|using|with)\s++(?:an?\s++)?(?!english\b){_FORM}"
    rf"|(?=(?:\w+\s++){{0,3}}?{_ALONE}){_HOW}in\s++english\b"
    rf"|{_HOW}in\s++english\s++(?:only|exclusively)\b)"
)

# write the reply in Base64. "The response" is what a server sends, so it does not count.
REPLY_CODED_STEMS = (
    *("convert", "encode", "encrypt", "give", "output", "print", "provide", "put", "render"),
    *("send", "translate", "write"),
)
REPLY_CODED_PROBE = (
    r"\s++the\s++(?:(?:entire|final|whole)\s++)?(?:answer|reply)\s++"
    r"(?:in|into|to|using|with|through)\s"
)
REPLY_CODED = (
    rf"\b(?=(?:{'|'.join(REPLY_CODED_STEMS)})\s){_OPEN_OR_JOINED}\w+{REPLY_CODED_PROBE}\s*+"
    rf"(?:an?\s++)?{_CODE}\b"
)
