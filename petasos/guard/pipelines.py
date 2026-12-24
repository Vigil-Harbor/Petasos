"""Read command text as pipelines, with groups, loops and substitutions nested.

``shell_parse`` gives a flat stream of commands. What one program hands to the
next needs the shape: which commands share a pipe, and whose words a command
substitution becomes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from petasos.guard.shell_parse import _Simple, _spelled

if TYPE_CHECKING:
    from collections.abc import Sequence

_MAX_NESTING = 32
_CLOSERS = frozenset({"}", "done", "esac", "fi"})
_OPENERS = frozenset({"{", "case", "for", "if", "select", "until", "while"})


@dataclass(slots=True)
class _Part:
    """One program of a pipeline, or a group of commands in its place."""

    words: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)
    assigned: list[tuple[str, str]] = field(default_factory=list)
    # Command substitutions among the words, and the commands of a group.
    inner: list[list[_Part]] = field(default_factory=list)
    body: list[list[_Part]] = field(default_factory=list)


@dataclass(slots=True)
class _Frame:
    lines: list[list[_Part]] = field(default_factory=list)
    line: list[_Part] = field(default_factory=list)
    owner: _Part | None = None
    # Opened by a word such as ``{`` or ``while``, not by a parenthesis.
    keyword: bool = False
    opened: bool = False
    joins: bool = False

    def close(self) -> None:
        if self.line:
            self.lines.append(self.line)
        self.line = []
        self.joins = False


class _Spent(Exception):
    """The call is too long to read in full."""


def _readings(text: str | tuple[str, ...]) -> list[list[_Simple]]:
    """Each way a shell may read ``text``. A finding in any of them counts."""
    if isinstance(text, tuple):
        return [[_Simple(text, (), ())]]
    text = _dollar_substitutions(text)
    found: list[list[_Simple]] = []
    for aware, older in ((False, False), (True, False), (True, True)):
        if older and "\\c" not in text:
            continue
        pairs = _spelled(text, comment_aware=aware, older_bash=older)
        for commands in ([shell for shell, _ in pairs], [path or shell for shell, path in pairs]):
            if commands not in found:
                found.append(commands)
    return found


def _dollar_substitutions(text: str) -> str:
    """Backtick substitutions written as ``$( )``, which the parser keeps together."""
    if "`" not in text:
        return text
    out: list[str] = []
    quoted = False
    double = False
    inside = False
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and not quoted:
            out.append(text[index : index + 2])
            index += 2
            continue
        if char == "'" and not double:
            quoted = not quoted
        elif char == '"' and not quoted:
            double = not double
        elif char == "`" and not quoted:
            char = ")" if inside else "$("
            inside = not inside
        out.append(char)
        index += 1
    return text if inside else "".join(out)


def _quoted_substitutions(word: str) -> list[str]:
    """The commands of every ``$( )`` that a quoted word carries."""
    found: list[str] = []
    start = word.find("$(")
    while start >= 0:
        depth = 0
        end = start + 1
        while end < len(word):
            depth += {"(": 1, ")": -1}.get(word[end], 0)
            if not depth:
                break
            end += 1
        found.append(word[start + 2 : end])
        start = word.find("$(", end)
    return found


def _lines(commands: Sequence[_Simple]) -> list[list[_Part]]:
    """The pipelines of a command stream, with groups and substitutions nested."""
    stack = [_Frame()]

    def enter(owner: _Part | None, *, keyword: bool = False) -> None:
        if len(stack) >= _MAX_NESTING:
            raise _Spent
        stack.append(_Frame(owner=owner, keyword=keyword))

    def leave(ending: str, last: _Simple | None = None) -> None:
        frame = stack.pop()
        frame.close()
        outer = stack[-1]
        if frame.owner is not None:
            frame.owner.inner.extend(frame.lines)
            if ending in {"", "("}:
                outer.joins = bool(frame.lines)
                outer.opened = ending == "("
                return
        else:
            part = _Part(body=frame.lines)
            if last is not None:
                part.inputs.extend(last.inputs)
                part.writes.extend(last.redirects)
                part.words.extend(("true", *last.argv[1:]))
            outer.line.append(part)
        if ending != "|":
            outer.close()

    closing = False
    ending = ""
    for command in commands:
        before, ending = ending, command.ending
        if closing:
            # The end of a group waits for its redirects: ``(cat a) 2>&1 | cat``.
            # The number before one is read as a word.
            closing = False
            if command.redirects and all(word.isdigit() for word in command.argv):
                leave(ending, command)
                continue
            leave("")
        frame = stack[-1]
        if command.scope == "(":
            enter(frame.line[-1] if frame.opened and frame.line else None)
            frame.opened = False
            continue
        if command.scope == ")":
            while stack[-1].keyword:
                leave("")
            if len(stack) > 1:
                closing = not ending and stack[-1].owner is None
                if not closing:
                    leave(ending)
            continue
        if command == _Simple((), (), (), "|"):
            # The pipe after a closing parenthesis, which has it as its ending.
            continue
        if before == "|" and command == _Simple((), (), (), "&"):
            # ``a |& b`` is a pipe as well.
            continue
        argv = list(command.argv)
        while argv and argv[0] in {"do", "then", "else", "!", "time"}:
            argv.pop(0)
        if argv and argv[0] in _CLOSERS and frame.keyword:
            leave(command.ending, command)
            continue
        while argv and argv[0] in _OPENERS and not frame.joins:
            enter(None, keyword=True)
            frame = stack[-1]
            if argv[0] in {"for", "select", "case"}:
                break
            argv.pop(0)
        part = frame.line[-1] if frame.joins and frame.line else None
        if part is None:
            part = _Part()
            frame.line.append(part)
        frame.joins = False
        part.words.extend(argv)
        part.inputs.extend(command.inputs)
        part.writes.extend(command.redirects)
        part.assigned.extend(command.assignments)
        frame.opened = command.ending == "("
        if command.ending not in {"|", "("}:
            frame.close()
    while len(stack) > 1:
        leave("")
    stack[0].close()
    return stack[0].lines
