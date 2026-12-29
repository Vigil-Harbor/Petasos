"""Find a command that program text starts, in a language not read here."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.bounds import _UNREAD
from petasos.guard.decoded import read_literals
from petasos.guard.shell_parse import _closing
from petasos.guard.surface import GuardrailHit
from petasos.guard.written import _DECODING, _NAME

if TYPE_CHECKING:
    from collections.abc import Callable

_CODE_RUNS = re.compile(
    r"\b(?:system|popen\d?|Popen|run|call|check_call|check_output|getoutput|getstatusoutput"
    r"|exec\w*|spawn\w*|eval|shell_exec|passthru|proc_open|create_subprocess_\w+)\b[ \t]*\(?"
    r"|\bqx\b|%x|`"
)
_CODE_STRING = re.compile(r"""'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|`([^`]*)`""", re.DOTALL)
_CODE_BINDS = re.compile(r"(?<!\w)([A-Za-z_]\w*)[ \t]*=(?!=)([^\n;]*)")
# Each call's argument is read once. Program text with more calls than this, and
# a decoder, is not cleared.
_MOST_CALLS = 200


def code_hit(code: str, judge: Callable[[str], GuardrailHit | None]) -> GuardrailHit | None:
    """Program text, in a language not read here, that starts a command."""
    if _CODE_RUNS.search(code) is None:
        return None
    code, texts = read_literals(code)
    for text in texts:
        hit = judge(text) or code_hit(text, judge)
        if hit is not None:
            return hit
    if runs_decoded(code):
        return GuardrailHit("settings", _UNREAD)
    strings = [
        re.sub(r"\\(.)", r"\1", next(part for part in match.groups() if part is not None))
        for match in _CODE_STRING.finditer(code)
    ]
    for script in dict.fromkeys((*strings, " ".join(strings), "".join(strings))):
        hit = judge(script) if " " in script else None
        if hit is not None:
            return hit
    return None


def runs_decoded(code: str) -> bool:
    """True when program text starts a command made from decoded text."""
    if _DECODING.search(code) is None:
        return False
    names = {
        match.group(1) for match in _CODE_BINDS.finditer(code) if _DECODING.search(match.group(2))
    }
    for count, match in enumerate(_CODE_RUNS.finditer(code)):
        if count >= _MOST_CALLS:
            return True
        if match.group().endswith("("):
            given = code[match.end() : _closing(code, match.end() - 1)]
        else:
            given = code[match.end() :].split("\n", 1)[0]
        if _DECODING.search(given) or not names.isdisjoint(_NAME.findall(given)):
            return True
    return False
