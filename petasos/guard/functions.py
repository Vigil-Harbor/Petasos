"""Read ``"$@"`` in a shell function as the words the function is called with.

``retry() { "$@" || "$@"; }; retry make test`` runs ``make test``. When every call
of the function stands in the text, its body is written out at each call, so the
command gets the answer it gets on its own. Whatever could call the function
unseen, or change its arguments, leaves the text as it is: ``"$@"`` may then hold
any word of it (see ``unread``).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.shell_parse import _parse, _strip_wrappers
from petasos.guard.written import _word_end

if TYPE_CHECKING:
    from petasos.guard.shell_parse import _Simple

_GIVEN = '"$@"'
# Each function is looked for in the whole text, once for each of them. Past this
# many characters read, the text is left as it is.
_MOST_READ = 2_000_000
_NAMED = (
    r"(?:^|(?<=[;&|\s({]))"
    r"(?:function[ \t]+([A-Za-z_][\w-]*)[ \t]*(?:\([ \t]*\))?|([A-Za-z_][\w-]*)[ \t]*\([ \t]*\))"
)
_DEFINED = re.compile(_NAMED + r"\s*\{(?=\s)")
_PIECE = re.compile(
    r"(?<!\S)#[^\n]*|'[^']*'|\"(?:\\.|[^\"\\])*\"|\\.|\$\{[^}]*\}|[{}'\"]", re.DOTALL
)
# What may stand in front of a call. A pipe or a ``<`` hands it text to read.
_BEFORE = re.compile(r"(?:^|[;&\n({!]|\|\||\b(?:then|do|else|elif|if|while|until))$")
_FED = re.compile(r"(?<!\|)\|&?[\s\\]*$")
_AFTER = re.compile(r"[ \t]*(?:$|[;&|\n)]|\d?>)")
# These run text, or another shell, that may call a function by a name not seen here.
_CALLS_UNSEEN = frozenset({"alias", "coproc", "declare", "eval", "source", ".", "trap", "typeset"})


def calls_written_out(text: str) -> str | None:
    """``text`` with no ``"$@"`` left in it, or ``None`` when that is not certain."""
    if _GIVEN not in text:
        return None
    while _GIVEN in text:
        if len(text) * text.count(_GIVEN) ** 2 > _MOST_READ:
            return None
        for match in _DEFINED.finditer(text):
            end = _body_end(text, match.end())
            if end < 0 or _GIVEN not in text[match.end() : end]:
                continue
            name = match.group(1) or match.group(2)
            outside = f"{text[: match.start()]} : {text[end + 1 :]}"
            written = _inlined(name, text[match.end() : end], outside)
            if written is not None:
                text = written
                break
        else:
            return None
    return None if re.search(r"\$\{?[@*]", text) else text


def _body_end(text: str, index: int) -> int:
    """Where the brace that closes a function body stands, or -1."""
    depth = 1
    for piece in _PIECE.finditer(text, index):
        if piece.group() in {"'", '"'}:
            return -1
        depth += {"{": 1, "}": -1}.get(piece.group(), 0)
        if depth == 0:
            return piece.start()
    return -1


def _inlined(name: str, body: str, text: str) -> str | None:
    """``text`` with ``body`` in the place of each call of ``name``, or ``None``."""
    inner, commands = _parse(body), _parse(text)
    calls = [command for command in commands if _called(command) == name]
    word = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
    found = list(word.finditer(text))
    # The words without their quotes hold the name as often as the text does.
    said = "\n".join("\n".join((*c.argv, *c.redirects)) for c in commands)
    if not calls or not len(found) == len(calls) == len(word.findall(said)):
        return None
    if not _runs_program(name, body) or "#" in body or "<<" in body or not _passes_on(body, inner):
        return None
    if any(map(_may_call_unseen, (*inner, *commands))):
        return None
    shifts = any(_called(command) == "shift" for command in inner)
    out: list[str] = []
    done = 0
    for match, call in zip(found, calls, strict=True):
        words, end = _arguments(text, match.end())
        plain = not re.search(r"[$`#]", text[match.end() : end])
        same = _parse(text[match.start() : end])
        if not plain or call.assignments or len(same) != 1 or _called(same[0]) != name:
            return None
        if same[0].argv != call.argv[-len(same[0].argv) :]:
            return None
        if not _BEFORE.search(text[: match.start()].rstrip(" \t")) or not _AFTER.match(text, end):
            return None
        if _FED.search(text[: match.start()]) or "<" in text[end:].partition("\n")[0]:
            return None
        # ``shift`` drops words from the front, how many is not worked out.
        first = range(len(words) + 1 if shifts else 1)
        if len(first) * (len(body) + end - match.end()) > _MOST_READ // len(found):
            return None
        bodies = (body.replace(_GIVEN, " ".join(words[at:])) for at in first)
        out += [text[done : match.start()], "{\n", *(f"{each}\n" for each in bodies), "}"]
        done = end
    result = "".join((*out, text[done:]))
    return result if _runs_program(name, result) else None


def _runs_program(name: str, text: str) -> bool:
    """Whether ``text`` holds ``name`` only as ``command NAME``, which passes the function by."""
    apart = rf"(?<![\w-]){re.escape(name)}(?![\w-])"
    direct = re.findall(rf"(?:^|(?<=[\s;&|({{]))command[ \t]+{apart}", text)
    if direct and re.search(r"\bcommand[ \t]*\(|\bfunction[ \t]+command\b", text):
        return False
    return len(direct) == len(re.findall(apart, text))


def _called(command: _Simple) -> str:
    argv = _strip_wrappers(command.argv)[0]
    return argv[0] if argv else ""


def _passes_on(body: str, commands: list[_Simple]) -> bool:
    """Whether the body only hands its arguments on, each ``"$@"`` as words of its own."""
    apart = re.findall(r'(?:(?<=[\s;&|(!])|^)"\$@"(?=[\s;&|)<>]|$)', body)
    words = [word for command in commands for word in command.argv if "$@" in word]
    if len(apart) != body.count("$@") or words != ["$@"] * len(apart):
        return False
    return not any(_called(command) == "set" for command in commands)


def _may_call_unseen(command: _Simple) -> bool:
    program = _called(command)
    if program in {"export", "set"}:
        # A function that is exported can be called by the shells started here.
        letter = "f" if program == "export" else "a"
        return any(
            word == "allexport" or (word[:1] == "-" and letter in word) for word in command.argv
        )
    return program in _CALLS_UNSEEN or (
        program != "$@" and re.search(r"[$`]", program) is not None
    )


def _arguments(text: str, index: int) -> tuple[list[str], int]:
    """The words written after a name, as they are written, and where they end."""
    words: list[str] = []
    end = index
    while True:
        while text[index : index + 1] in {" ", "\t"}:
            index += 1
        if _AFTER.match(text, index) or text[index] in "(<":
            return words, end
        start, index = index, _word_end(text, index)
        end = index
        words.append(text[start:index])
