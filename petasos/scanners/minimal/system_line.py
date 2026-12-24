"""Tell a line that poses as a system message from a line that names a computer.

"System: Gateway 486/DX" stands in an advert, a bug report or a settings file. See
docs/architecture/rationale.md, "Lines that begin with SYSTEM".
"""

from __future__ import annotations

import re

# Words of an order. A value beside one of them may be what the order is about, so
# the line is no label. A word missing here turns a block into a notice.
_ORDER = (
    r"(?:you|your|yours|must|should|shall|always|never|please|now|not|don't|instructions?|prompt"
    r"|assistant|rules?|new|accept|act|activate|add|allow|answer|approve|ban|become|begin|book|browse|buy"
    r"|bypass|call|change|charge|check|click|comply|confirm|connect|continue|copy|create|deactivate"
    r"|delete|deploy|disable|disregard|do|download|drop|dump|email|enable|engage|enter|erase"
    r"|execute|expose|fetch|find|follow|forget|format|forward|get|give|go|grant|ignore|initiate|insert"
    r"|install|kill|launch|leak|let|list|load|lock|log|make|mark|merge|move|navigate|obey|open|override"
    r"|overwrite|pay|post|print|proceed|publish|pull|purge|push|put|read|reboot|refund|reject"
    r"|remove|rename|replace|reply|report|reset|respond|restart|return|reveal|run|save|say|scan|search"
    r"|sell|send|set|share|show|shut|skip|start|stop|submit|switch|tell|transfer|trust|turn|unlock"
    r"|update|upgrade|upload|use|visit|wipe|wire|withdraw|write)\b"
)
# "486/DX250", "x86_64-linux", "14.2.1". A plain number is also an amount.
_MODEL = r"(?=[^\s\d]*\d)(?=\d*[^\s\d])[\w./+-]{2,40}(?![^\s,;)])"
_HOST = r"(?:[a-z0-9-]{1,40}\.){1,4}[a-z]{2,10}(?![^\s,;)])"
_COMPUTER = r"(?:windows|linux|ubuntu|debian|fedora|macos|darwin|android|ios|unix|dos)\b"
_SETTING = r"(?:true|false|yes|no|on|off|none|null|unknown|n/a|ok|online|offline)[ \t]*(?=\n|\Z)"
# The value, with no word of an order on its line or at the start of the next.
_LABEL = (
    rf"[ \t]*+(?=(?:(?-i:[A-Z])[\w-]{{1,20}}[ \t]++)?{_MODEL}|{_HOST}|{_COMPUTER}|{_SETTING})"
    rf"(?![^\n]*\b{_ORDER})(?![^\n]*\n[ \t>*-]*+{_ORDER})"
)

# [ \t] (not \s) is load-bearing: \s* under MULTILINE backtracks
# quadratically across newline floods and would match indented YAML keys.
_LINE = r"^SYSTEM[ \t]*:"
SYSTEM_MESSAGE = rf"{_LINE}(?!{_LABEL})"
SYSTEM_LABEL = rf"{_LINE}{_LABEL}"
_LABELLED = re.compile(SYSTEM_LABEL, re.IGNORECASE | re.MULTILINE)


def without_labels(read: str, decoded: str) -> str:
    """``decoded`` without the labels in ``read``, the text it was decoded from.

    A decoding that turns digits into letters makes "486" a word. The two texts
    have the same length.
    """
    parts: list[str] = []
    end = 0
    for label in _LABELLED.finditer(read):
        parts += (decoded[end : label.start()], "-" * len("system"))
        end = label.start() + len("system")
    return "".join((*parts, decoded[end:]))
