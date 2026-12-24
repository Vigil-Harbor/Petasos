"""Write a value from a list in the text into the commands that use it.

``for d in a b; do rm -rf "$d"; done`` runs ``rm -rf a`` and ``rm -rf b``, and
``f() { rm "$1"; }; f a`` runs ``rm a``. Each reading made here has one word of
the list, or the words of the call, in the place of the variable. It is judged
like any other text (see ``unread``), so it can only add an answer.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.functions import _DEFINED, _NAMED, _arguments, _body_end
from petasos.guard.shell_parse import _closing, _heredocs, _HereString, _parse
from petasos.guard.written import _printed, _TooManyLevels, _word_end

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

# Functions that call one another are written into each other this many times.
_MOST_CALLS = 8
# The longest text that calls are written into, in characters.
_MOST_WRITTEN = 200_000
_STARTS = (
    r"(?:^|(?<=[;&|({!\n`])|(?<=\bthen)|(?<=\belse)|(?<=\belif)|(?<=\bdo)|(?<=\bif)"
    r"|(?<=\bwhile)|(?<=\buntil))[ \t]*(?:(?:time|command|builtin|\w+=[^\s;&|]*)[ \t]+)*"
)
_IN_PARENTHESES = re.compile(_NAMED + r"\s*\(")
_LOOP = re.compile(
    r"\b(?:for|select)[ \t]+([A-Za-z_]\w*)(?:(\s+in)\b(?=[ \t\\])|(?=\s*(?:;|\n|do\b)))"
)
_ARRAY = re.compile(r"(?<![\w$.{-])([A-Za-z_]\w*)(?:\+?=\(|\[[^\]\n]*\]\+?=(?=[^\s(]))")
_KEY = re.compile(r"\A\[[^\]\n]*\]=")
_SET = re.compile(_STARTS + r"set[ \t]+--(?=[ \t])")
_READ = re.compile(
    _STARTS + r"read((?:[ \t]+-(?:[a-qs-z][ \t]+(?:'[^']*'|\"[^\"]*\"|[^\s;'\"]+)|\w+))*)"
    r"((?:[ \t]+[A-Za-z_]\w*)+)(?=[ \t]*(?:[;\n|&)<]|$))"
)
_FILLS = re.compile(
    _STARTS + r"(?:(?:mapfile|readarray)(?:[ \t]+-\w+)*|read(?:[ \t]+-\w+)*[ \t]+-\w*a)"
    r"[ \t]+([A-Za-z_]\w*)(?=[ \t]*(?:[;\n|&)<]|$))"
)
_TURNS = re.compile(r"\b(?:while|until)\b[^;&|\n]*\Z")
# Where the body of a loop begins and ends. What is quoted or in a comment does not count.
_BODY = re.compile(
    r"'[^']*'|\\.|(?<!\S)#[^\n]*|\"(?:\\.|[^\"\\])*\""
    r"|(?:(?<=[;&|\n(){}])|(?<=\bdo)|(?<=\bthen)|(?<=\belse))[ \t]*(do|done)(?![\w=./-])",
    re.DOTALL,
)
# A use of ``$1``, ``$@`` or an array. Then the same beside what a shell leaves alone and
# quoted texts.
_USE = (
    r"\\.|\$(?:([1-9@*])|\{(\d+|[@*])(?:[^}\w][^}]*)?\}"
    r"|\{([A-Za-z_]\w*)(?:\[([^\]\n]*)\])?[^}\n]*\}|([A-Za-z_]\w*))"
)
_INSIDE = re.compile(_USE, re.DOTALL)
_PARTS = re.compile(rf"{_USE}|'[^']*'|(?<!\S)#[^\n]*|\"(?:\\.|[^\"\\])*\"", re.DOTALL)


def listed_readings(text: str, pick: Callable[[Iterable[str]], list[str]]) -> Iterator[str]:
    """``text`` with the first list in it written out, once for each word of a loop's list.

    What stands after it is written out when the reading is read in its turn. ``pick``
    keeps the words that can reach something protected. Only those get a reading.
    """
    called = _calls_written_in(text, pick)
    if called is not None:
        yield called
        return
    for match in _SET.finditer(text):
        words, end = _arguments(text, match.end())
        written = _with_words(text[end:], words, "", "set") if pick(words) else None
        if written is not None:
            yield text[: match.start()] + "".join(written)
            return
    for match in _FILLS.finditer(text):
        words = pick(_said_here(text))
        for word in words:
            yield f"{text[: match.start()]} {match[1]}=({word}); :{text[match.end() :]}"
        if words:
            return
    whole = text
    # From the last to the first, so that where each one starts stays the same.
    for name, (start, words) in reversed(_arrays(text).items()):
        written = _with_words(whole[start:], words, name, name) if pick(words) else None
        if written is not None:
            whole = whole[:start] + "".join(written)
    if whole != text:
        yield whole
        return
    for match in _LOOP.finditer(text):
        words, end = _arguments(text, match.end()) if match[2] else ([], match.end())
        if not re.compile(rf"\$\{{?{match[1]}\b").search(text, end):
            continue
        if any("$(" in word or "`" in word for word in words):
            words = [word for word in words if "$(" not in word and "`" not in word]
            words += _said_here(text)
        words = pick(words)
        ends = _loop_end(text, end)
        for word in words:
            body = text[end : None if word is words[-1] else ends]
            yield f"{text[: match.start()]}{match[1]}={word}; while :{body}"
        if words:
            return
    for match in _READ.finditer(text):
        before = text[: match.start()].rstrip()
        turns = _TURNS.search(text, 0, match.start(1))
        piped = turns is not None or before.rstrip("({ \t\n").endswith("|")
        words = pick(_said_here(text, printed=piped))
        ends = None if turns is None else _loop_end(text, match.end())
        for word in words:
            given = "".join(f"{name}={word}; " for name in match[2].split())
            body = text[match.end() : None if word is words[-1] else ends]
            yield f"{text[: match.start()]} {given}:{body}"
        if words:
            return


def _loop_end(text: str, index: int) -> int | None:
    """Where the loop whose list or ``read`` ends at ``index`` is over, or ``None``.

    What follows a loop sees only its last word, so the other words are read without it.
    """
    if "<<" in text:
        # The lines of a document look like commands here.
        return None
    depth = 0
    for part in _BODY.finditer(text, index):
        depth += {"do": 1, "done": -1}.get(part[1], 0)
        if part[1] == "done" and depth <= 0:
            return part.end()
    return None


def _arrays(text: str) -> dict[str, tuple[int, list[str]]]:
    """Where each array is first set, and every word put into it but for its own words again."""
    arrays: dict[str, tuple[int, list[str]]] = {}
    at = 0
    while match := _ARRAY.search(text, at):
        name = match[1]
        if match[0].endswith("("):
            at = _closing(text, match.end() - 1)
            words = _arguments(text[match.end() : at].replace("\n", " "), 0)[0]
        else:
            at = _word_end(text, match.end())
            words = [text[match.end() : at]]
        own = re.compile(rf"\$\{{?{name}\b")
        held = arrays.setdefault(name, (match.start(), []))[1]
        held += [_KEY.sub("", word, count=1) for word in words if not own.search(word)]
    return arrays


def _calls_written_in(text: str, pick: Callable[[Iterable[str]], list[str]]) -> str | None:
    """``text`` with the body of each function in the place of its calls, or ``None``."""
    bodies: dict[str, str] = {}
    outside: list[str] = []
    at = 0
    while match := min(
        filter(None, (_DEFINED.search(text, at), _IN_PARENTHESES.search(text, at))),
        key=lambda found: found.start(),
        default=None,
    ):
        apart = match[0].endswith("(")
        end = _closing(text, match.end() - 1) if apart else _body_end(text, match.end())
        outside.append(text[at : match.start()])
        if end < 0:
            outside.append(match[0])
            at = match.end()
            continue
        name = match[1] or match[2]
        # Defined twice, a call may run either.
        bodies[name] = f"{bodies.get(name, '')}{text[match.end() : end]}\n"
        outside.append(":")
        at = end + 1
    if not bodies:
        return None
    names = "|".join(map(re.escape, sorted(bodies, key=len, reverse=True)))
    call = re.compile(rf"({_STARTS})({names})(?=[\s;&|)<>]|$)")
    rest = "".join((*outside, text[at:]))
    changed = False
    for _level in range(_MOST_CALLS):
        out: list[str] = []
        done = 0
        for match in call.finditer(rest):
            if match.start() < done:
                continue
            words, end = _arguments(rest, match.end())
            if pick(words):
                body = _with_call(bodies[match[2]], words, match[2])
                out += [rest[done : match.start()], match[1], "{ ", body, "\n}"]
                done = end
        if not out:
            return rest if changed else None
        rest, changed = "".join((*out, rest[done:])), True
        if len(rest) > _MOST_WRITTEN:
            break
    raise _TooManyLevels


def _with_call(body: str, words: list[str], name: str) -> str:
    """``body`` as it runs when its function is called with ``words``."""
    # ``shift`` drops words from the front, how many is not worked out.
    first = range(len(words) if re.search(r"\bshift\b", body) else 1)
    readings = (_with_words(body, words[at:], "", name) or (body,) for at in first)
    return "\n".join(map("".join, readings))


def _with_words(text: str, words: list[str], array: str, label: str) -> tuple[str, str] | None:
    """``text`` with ``words`` for its ``$1`` and ``$@``, or for the uses of ``array``.

    ``None`` says that nothing in it uses them. A word of its own is given to a
    variable first, so that it keeps its quotes wherever it is used. That is the
    first part of what is returned.
    """
    if not array:
        text = _LOOP.sub(lambda loop: loop[0] if loop[2] else loop[0] + ' in "$@"', text)
    prefix = f"_w_{re.sub(r'[^a-zA-Z0-9]', '_', label)}_"
    used: set[int] = set()
    every = " ".join(words)

    def write(part: re.Match[str]) -> str:
        whole = part[0]
        if whole[0] == '"':
            use = _INSIDE.fullmatch(whole[1:-1])
            if use is not None and whole[1] == "$" and of(use) == every:
                return every
            return f'"{_INSIDE.sub(write, whole[1:-1])}"'
        value = of(part) if whole[0] == "$" else None
        return whole if value is None else value

    def of(use: re.Match[str]) -> str | None:
        if array:
            if (use[3] or use[5]) != array:
                return None
            index = use[4] or "0"
        else:
            index = use[1] or use[2] or ""
            index = str(int(index) - 1) if index.isdigit() else index
        if index.isdigit() and int(index) < len(words):
            used.add(int(index))
            return f"${{{prefix}{index}}}"
        if array:
            # A place this does not know in it holds any word of it.
            return every
        return every if index and not index.isdigit() and index != "-1" else None

    written = _PARTS.sub(write, text)
    if written == text:
        return None
    return "".join(f"{prefix}{index}={words[index]}; " for index in sorted(used)), written


def _said_here(text: str, *, printed: bool = True) -> list[str]:
    """Each word the text prints or hands over itself, which a ``read`` may be given."""
    lines = [line for _opener, body in _heredocs(text) for line in body.split("\n")]
    for command in _parse(text):
        lines += [word for word in command.argv if isinstance(word, _HereString)]
        lines += (printed and _printed(command.argv)) or ()
    words = (word for line in lines for word in (line, *line.split()) if word.strip())
    return [
        "'" + word.replace("'", "'\\''") + "'" if re.search(r"[\s'\"`$;&|()<>#]", word) else word
        for word in dict.fromkeys(words)
    ]
