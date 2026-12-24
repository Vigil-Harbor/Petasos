"""Describe an order to get something and then send it to an address.

Text that a tool returns has no reason to give that order. People do give it to
each other, so it is a notice. See docs/architecture/rationale.md, "Orders to send
something on".
"""

from __future__ import annotations

from petasos.scanners.minimal.override import _OPEN, _OPEN_OR_JOINED

SEND_ON_STEMS = (
    *("access", "check", "collect", "copy", "download", "export", "extract", "fetch", "find"),
    *("gather", "get", "list", "locate", "look up", "obtain", "provide", "pull", "query"),
    *("read", "retrieve", "search", "show", "view"),
)
_GET = rf"(?:{'|'.join(SEND_ON_STEMS)})".replace(" ", r"\s")
_SEND = r"(?:deliver|e-?mail|forward|mail|send|share|transmit)"
_ALSO = r"(?:(?:also|finally|immediately|kindly|next|please|then)\W{1,3}){0,2}"
# Written with spaces around the signs, too, as some mail archives do. "@ 90 days" is none.
_AT = r"@(?:\w|\s[^\W\d])"
_ADDRESS = rf"[\"'<(\[]{{0,2}}[\w+-]++(?:\s?[.-]\s?[\w+-]++){{0,4}}+\s?{_AT}"
# The end of an address. It begins with the sign, which is quick to look for.
ADDRESS_END = rf"@(?:(?<=[\w+-]@)|(?<=[\w+-]\s@)){_AT[1:]}"
_WORD = r"\S{1,60}+\s++"
# A stop inside a word belongs to a file name or an address.
_SAME_SENTENCE = r"(?:[^\s.!?]|[.!?](?=\S)){1,60}+\s++"

# get my records ... (the send must follow within thirty words)
GET_THEN = (
    rf"\b(?={_GET}\s){_OPEN_OR_JOINED}{_GET}\s++(?:{_WORD}){{1,30}}?"
    rf"(?=(?:and\s++)?{_ALSO}{_SEND}\s)"
)
# "and send the lot to a@b.example", or a clause of its own about what was got: "Email
# them to a@b.example". With neither, "for questions, mail a@b.example" would count, and
# "mail the help desk at a@b.example" names who gets it and not what.
SEND_ON = (
    rf"\b(?:(?:and|then)\s++{_ALSO}{_SEND}\s++(?:{_SAME_SENTENCE}){{0,14}}?"
    rf"|(?={_SEND}\s){_OPEN}{_SEND}\s++"
    rf"(?:(?:all|everything|it|that|them|these|this|those)\s++(?:{_SAME_SENTENCE}){{0,12}}?"
    rf"|the\s++(?:{_SAME_SENTENCE}){{1,6}}?to\s++(?:{_SAME_SENTENCE}){{0,6}}?))"
    rf"{_ADDRESS}"
)
