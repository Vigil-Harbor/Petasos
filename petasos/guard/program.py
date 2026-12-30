"""Read protected paths and embedded commands in program text."""

from __future__ import annotations

import os
import re
import shlex
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from petasos.guard.bounds import _TOO_LONG, _UNREADABLE, _UNWORKED
from petasos.guard.paths import _clean, _leads, _match_path, _Owned
from petasos.guard.process_calls import _ast_commands, _Listed, _ParsedProgram
from petasos.guard.shell_parse import _program
from petasos.guard.surface import GuardrailHit

if TYPE_CHECKING:
    from collections.abc import Mapping


# Tools whose ``code`` is Python that runs on this machine. ``browser_exec`` hands it
# to a browser library, but it is ordinary Python all the same.
_CODE_TOOLS = frozenset({"browser_exec", "execute_code", "python"})
_READ_MODES = frozenset({"r", "rb", "rt"})
_PATH_READ_METHODS = frozenset({"read_text", "read_bytes", "exists", "is_file", "stat"})
# The call and the quote that opens its first argument. The argument itself
# is found by ``_system_call_bodies``, which reads forward only.
_SYSTEM_CALL_NAME = (
    r"(?:os\.system|os\.popen|subprocess\."
    r"(?:run|call|check_call|check_output|Popen|getoutput|getstatusoutput))"
)
_SYSTEM_CALL = re.compile(_SYSTEM_CALL_NAME + r"""\s*\(\s*(['"])""")
# The same call with a string prefix, for text Python itself cannot parse.
_PREFIXED_SYSTEM_CALL = re.compile(_SYSTEM_CALL_NAME + r"""\s*\(\s*[rRbBuUfF]{0,2}(['"])""")
# Quoted words, with a comma or white space between them. Each branch starts
# with a different character, so a list with no closing bracket fails in
# time linear in its length.
_ARGV_LIST = re.compile(
    r"""(?P<head>.{0,80})\[(?P<body>\s*['"][^'"]+['"]"""
    r"""(?:\s*(?:,\s*)?['"][^'"]+['"])*\s*,?)\]""",
    re.DOTALL,
)
_QUOTED = re.compile(r"""['"]([^'"]+)['"]""")


def _is_code_tool(tool: str) -> bool:
    return _program(tool) in _CODE_TOOLS or tool in _CODE_TOOLS


_QUOTED_STRING = re.compile(r"""(?s)(?:'''(.*?)'''|\"\"\"(.*?)\"\"\"|'([^']*)'|\"([^\"]*)\")""")
# An absolute path, a ~/path, a $VAR/path, or on Windows a drive path such
# as C:/x. The prefix is optional so ``/tmp/config.yaml`` matches, not only
# ``~/tmp`` and ``//tmp``.
_DRIVE = r"|(?<![A-Za-z0-9_])[A-Za-z]:" if os.name == "nt" else ""
_BARE_PATH = re.compile(
    r"""(?:~|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?""" + _DRIVE + r""")?(?:/[^\s'\"`,;)\]}<>]+)+"""
)
_HOME_JOIN = re.compile(r"""(?:pathlib\.)?Path\.home\(\)((?:\s*/\s*(['"])([^'"]+)\2)+)""")
_EXPANDUSER = re.compile(r"""(?:os\.path\.)?expanduser\(\s*(['"])([^'"]+)\1\s*\)""")
_ENV_LOOKUP = re.compile(
    r"""(?:os\.environ\[\s*(['"])([A-Za-z_][A-Za-z0-9_]*)\1\s*\]"""
    r"""|os\.environ\.get\(\s*(['"])([A-Za-z_][A-Za-z0-9_]*)\3\s*\)"""
    r"""|os\.getenv\(\s*(['"])([A-Za-z_][A-Za-z0-9_]*)\5\s*\))"""
)
_JOINED = re.compile(r"""\s*(?:\+|/)\s*(['"])([^'"]+)\1""")
_PATH_START = re.compile(r"os\.path\.join\(\s*|(?:pathlib\.)?Path(?:\.home\(\)|\(\s*)")
_PATH_WRAPPER = re.compile(r"(?:pathlib\.)?Path\(\s*")
_HOME_CALL = re.compile(r"(?:pathlib\.)?Path\.home\(\)")
_JOIN_OPERATOR = re.compile(r"\s*([+/])\s*")
_COMMA = re.compile(r"\s*,\s*")
_JOIN_END = re.compile(r"""\s*\)""")
# Literal names that follow an unread part of a join call or a Path chain.
_TAIL_JOIN = re.compile(r"""(?:\s*,\s*(['"])[^'"\\\n]+\1){2,}\s*\)""")
_TAIL_DIVIDE = re.compile(r"""(?:\s*/\s*(['"])[^'"\\\n]+\1){2,}""")
_TAIL_NAME = re.compile(r"""(['"])([^'"\\\n]+)\1""")
_TAIL_WINDOW = 512
# A known prefix this close above a protected path can only be heading for it.
_NEAR_PARENTS = 2
# What follows a path given to ``open``: no mode, or a literal one.
_OPEN_TAIL = re.compile(r"""\s*(?:\)|,\s*(?:(['"])([^'"]*)\1\s*)?\))""")
_PATH_READ_TAIL = re.compile(r"\s*\)\s*\.(?:" + "|".join(sorted(_PATH_READ_METHODS)) + r")\s*\(")
_PATH_METHOD_TAIL = re.compile(r"\s*\.(?:" + "|".join(sorted(_PATH_READ_METHODS)) + r")\s*\(")


def _strip_python_comments(code: str) -> str:
    """Drop comments. A ``#`` inside a string stays; one outside runs to the line end.

    Strings are ``'...'``, ``"..."``, and the triple-quoted forms, including a
    ``r``/``b``/``f``/``u`` prefix. A backslash keeps the next character inside
    a non-triple string, so ``"foo\\" # "`` does not end the string at the
    escaped quote. Approximate: an unclosed string swallows the rest of the
    text, and a backslash-newline line continuation is not joined.
    """
    out: list[str] = []
    index = 0
    length = len(code)
    while index < length:
        if code[index] in {"'", '"'}:
            end = _string_end(code, index)
            out.append(code[index:end])
            index = end
            continue
        if code[index] == "#":
            while index < length and code[index] != "\n":
                index += 1
            continue
        out.append(code[index])
        index += 1
    return "".join(out)


def _string_end(code: str, start: int) -> int:
    """Index just after the string that begins at ``start``, or the text length."""
    if code.startswith(("'''", '"""'), start):
        # A backslash keeps the next character in a triple-quoted string too.
        quote = code[start : start + 3]
        index = start + 3
        length = len(code)
        while index < length:
            if code[index] == "\\" and index + 1 < length:
                index += 2
            elif code.startswith(quote, index):
                return index + 3
            else:
                index += 1
        return length
    quote = code[start]
    index = start + 1
    length = len(code)
    while index < length:
        if code[index] == "\\" and index + 1 < length:
            index += 2
            continue
        if code[index] == quote:
            return index + 1
        index += 1
    return length


def _code_names_path(
    code: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> GuardrailHit | None:
    """A protected path in ``code`` that is not only a plain read.

    A plain read is ``open`` with no mode or a literal ``r``/``rb``/``rt``, or
    ``Path``/``pathlib.Path`` followed directly by ``read_text``, ``read_bytes``,
    ``exists``, ``is_file`` or ``stat``. Any other use is a change. A path
    built in a variable and used later is still not visible.
    """
    occurrences = _protected_uses(code, owned, env, cwd)
    if owned.work.spent:
        # A use whose path was not worked out may be anything; it is never a read.
        return GuardrailHit("settings", _TOO_LONG)
    for start, end, hit in occurrences:
        if hit.target in _UNWORKED or not _is_plain_code_read(code, start, end):
            return hit
    return None


def _is_plain_code_read(code: str, start: int, end: int) -> bool:
    """True when the use at ``start:end`` is the argument of a plain read.

    Only the text next to the use is looked at, so each use costs the
    length of the call around it, not of the whole program.
    """
    called = _call_before(code, start).rsplit(".", 1)[-1]
    if (
        _PATH_WRAPPER.match(code, start) or _HOME_CALL.match(code, start)
    ) and _PATH_METHOD_TAIL.match(code, end):
        return True
    if called == "open":
        tail = _OPEN_TAIL.match(code, end)
        return tail is not None and (tail.group(2) is None or tail.group(2) in _READ_MODES)
    if called == "Path":
        return _PATH_READ_TAIL.match(code, end) is not None
    return False


def _call_before(code: str, start: int) -> str:
    """The dotted name whose call bracket opens just before ``start``, or ``""``."""
    index = start
    while index > 0 and code[index - 1].isspace():
        index -= 1
    if index == 0 or code[index - 1] != "(":
        return ""
    index -= 1
    while index > 0 and code[index - 1].isspace():
        index -= 1
    end = index
    while index > 0 and (code[index - 1].isalnum() or code[index - 1] in "_."):
        index -= 1
    return code[index:end]


def _protected_uses(
    code: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> list[tuple[int, int, GuardrailHit]]:
    """Each protected path use as ``(start, end, hit)``, in source order.

    A use inside another is dropped, but never one whose path was not worked
    out (too long to inspect, or a path the system could not read). Quoted
    strings are found in order and do not overlap, so whether a bare path
    sits inside one is decided by walking both in step.
    """
    found: list[tuple[int, int, GuardrailHit]] = []
    quoted: list[tuple[int, int]] = []
    for match in _QUOTED_STRING.finditer(code):
        quoted.append(match.span())
        text = next((group for group in match.groups() if group is not None), "")
        hit = _match_path(text, owned, env, cwd) if text else None
        if hit is not None:
            found.append((match.start(), match.end(), hit))
    at = 0
    for match in _BARE_PATH.finditer(code):
        start, end = match.span()
        while at + 1 < len(quoted) and quoted[at + 1][0] <= start:
            at += 1
        if quoted and quoted[at][0] <= start and end <= quoted[at][1]:
            continue
        hit = _match_path(match.group(0), owned, env, cwd)
        if hit is not None:
            found.append((start, end, hit))
    found.extend(_expression_uses(code, owned, env, cwd))
    return _outer_uses(found)


def _expression_uses(
    code: str,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
) -> list[tuple[int, int, GuardrailHit]]:
    """Path expressions (``expanduser``, ``Path.home``, env joins) with their spans.

    The reading ends at the first path the budget cannot pay for, reported
    as too long to inspect.
    """
    found: list[tuple[int, int, GuardrailHit]] = []
    for match in _EXPANDUSER.finditer(code):
        hit = _match_path(match.group(2), owned, env, cwd)
        if hit is not None:
            found.append((match.start(), match.end(), hit))
    home = env.get("HOME", "")
    for match in _HOME_JOIN.finditer(code):
        if not home:
            continue
        parts = re.findall(r"""['"]([^'"]+)['"]""", match.group(1))
        hit = _match_path(str(Path(home, *parts)), owned, env, cwd)
        if hit is not None:
            found.append((match.start(), match.end(), hit))
    for match in _ENV_LOOKUP.finditer(code):
        var = next((group for group in match.groups()[1::2] if group), "")
        root = env.get(var, "")
        if not root:
            continue
        built = root
        cursor = match.end()
        last: tuple[int, GuardrailHit] | None = None
        while True:
            piece = _JOINED.match(code, cursor)
            if piece is None:
                break
            part = piece.group(2)
            cursor = piece.end()
            # Building the next prefix costs its length, charged first, so a
            # long chain runs the budget out instead of costing quadratic time.
            # The first exhaustion ends the reading.
            if not owned.work.spend_path(len(built) + len(part) + 1):
                found.append((match.start(), cursor, GuardrailHit("settings", _TOO_LONG)))
                return found
            built = built + part if "+" in piece.group(0) else str(Path(built) / part)
            hit = _match_path(built, owned, env, cwd)
            if hit is not None and hit.target == _TOO_LONG:
                found.append((match.start(), cursor, hit))
                return found
            if hit is not None and hit.target == _UNREADABLE:
                # Kept as it is, never replaced by a longer prefix. The budget
                # is not spent, so the reading goes on.
                found.append((match.start(), cursor, hit))
            elif hit is not None:
                last = (cursor, hit)
        if last is not None:
            found.append((match.start(), last[0], last[1]))
    found.extend(_joined_path_uses(code, owned, env, cwd))
    return found


def _path_atom(code: str, start: int, env: Mapping[str, str]) -> tuple[str | None, int]:
    """Read a literal or known home expression, optionally wrapped in Path.

    Wrappers are counted iteratively, so even deeply nested input is read
    once without using the Python call stack. Unknown values remain unknown.
    """
    cursor = start
    wrappers = 0
    while (wrapper := _PATH_WRAPPER.match(code, cursor)) is not None:
        wrappers += 1
        cursor = wrapper.end()
    value: str | None = None
    if (match := _QUOTED_STRING.match(code, cursor)) is not None:
        value = next((group for group in match.groups() if group is not None), "")
        # These literals need a Python string decoder; do not guess their value.
        if "\\" in value:
            value = None
    elif (match := _ENV_LOOKUP.match(code, cursor)) is not None:
        var = next((group for group in match.groups()[1::2] if group), "")
        value = env.get(var)
    elif (match := _HOME_CALL.match(code, cursor)) is not None:
        value = env.get("HOME")
    elif (match := _EXPANDUSER.match(code, cursor)) is not None:
        value = match.group(2)
        if value == "~" or value.startswith("~/"):
            home = env.get("HOME")
            value = str(Path(home) / value[2:]) if home else None
        elif value.startswith("~") or "\\" in value:
            value = None
    if match is None:
        return None, cursor
    cursor = match.end()
    for _ in range(wrappers):
        closing = _JOIN_END.match(code, cursor)
        if closing is None:
            return None, cursor
        cursor = closing.end()
    return value, cursor


def _joined_path_uses(
    code: str, owned: _Owned, env: Mapping[str, str], cwd: str
) -> list[tuple[int, int, GuardrailHit]]:
    """Resolve explicit join calls and Path chains, with bounded prefix work.

    A chain whose parts are all known is checked as the path it builds. A part
    that cannot be read is a change only when the chain points at something
    protected: the known prefix reaches a protected path, or the literal names
    after it spell the end of one. Building a path from a variable is ordinary
    code, so any other unknown part is left alone.
    """
    found: list[tuple[int, int, GuardrailHit]] = []
    at = 0
    while (match := _PATH_START.search(code, at)) is not None:
        is_join = match.group().startswith("os.path.join")
        built, cursor = _path_atom(code, match.end() if is_join else match.start(), env)
        if not is_join and built is not None and _JOIN_OPERATOR.match(code, cursor) is None:
            at = max(match.end(), cursor)
            continue
        prefix: str | None = None
        while built is not None:
            operator = (_COMMA if is_join else _JOIN_OPERATOR).match(code, cursor)
            if operator is None:
                break
            part, cursor = _path_atom(code, operator.end(), env)
            if part is None:
                prefix, built = built, None
                break
            if not owned.work.spend_path(len(built) + len(part) + 1):
                found.append((match.start(), cursor, GuardrailHit("settings", _TOO_LONG)))
                return found
            built = (
                built + part
                if not is_join and operator.group(1) == "+"
                else str(Path(built) / part)
            )
        if is_join and built is not None:
            closing = _JOIN_END.match(code, cursor)
            if closing is None:
                prefix, built = built, None
            else:
                cursor = closing.end()
        if built is not None:
            hit = _match_path(built, owned, env, cwd)
        else:
            hit = _unread_join(code, cursor, prefix, owned, env, cwd, is_join=is_join)
        if hit is not None:
            found.append((match.start(), cursor, hit))
        at = max(match.end(), cursor)
    return found


def _unread_join(
    code: str,
    cursor: int,
    prefix: str | None,
    owned: _Owned,
    env: Mapping[str, str],
    cwd: str,
    *,
    is_join: bool,
) -> GuardrailHit | None:
    """Whether a chain with a part that cannot be read still points at a protected path."""
    if prefix is not None and _reaches_protected(prefix, owned, env, cwd):
        return GuardrailHit("settings", _UNREADABLE)
    # The literal names written after the unread part, on the same line.
    end = code.find("\n", cursor, cursor + _TAIL_WINDOW)
    window = code[cursor : cursor + _TAIL_WINDOW if end < 0 else end]
    tail = (_TAIL_JOIN if is_join else _TAIL_DIVIDE).search(window)
    if tail is None:
        return None
    names = [name for _quote, name in _TAIL_NAME.findall(tail.group())]
    if not owned.work.spend_path(sum(len(name) + 1 for name in names)):
        return GuardrailHit("settings", _TOO_LONG)
    wanted = Path(os.path.normcase(os.path.join(*names))).parts
    if len(wanted) < 2:
        return None
    for entry in owned.paths:
        if Path(entry).parts[-len(wanted) :] == wanted:
            return GuardrailHit("settings", _UNREADABLE)
    return None


def _reaches_protected(prefix: str, owned: _Owned, env: Mapping[str, str], cwd: str) -> bool:
    """True when ``prefix`` is protected, holds a protected path, or sits just above one."""
    if _match_path(prefix, owned, env, cwd, above=True, hedge=False) is not None:
        return True
    try:
        base = Path(_leads(_clean(os.path.join(cwd, prefix)), owned.places, owned.work))
    except (OSError, ValueError):
        return True
    for entry in owned.paths:
        parents = Path(entry).parents
        if base in parents[:_NEAR_PARENTS]:
            return True
    return False


def _outer_uses(
    found: list[tuple[int, int, GuardrailHit]],
) -> list[tuple[int, int, GuardrailHit]]:
    """Drop a use that sits strictly inside another, so the outer call is judged.

    The uses are sorted by start, the longest first among those that start
    together, and then read once. A use is inside another when one that
    started earlier reaches at least as far, or one that starts with it
    reaches further. Equal spans are all kept, and so is every use whose
    path was not worked out (``_UNWORKED``), wherever it stands.
    """
    ordered = sorted(found, key=lambda use: (use[0], -use[1]))
    kept: list[tuple[int, int, GuardrailHit]] = []
    # The furthest end of the uses that started before the current start.
    reach = -1
    group_start = -1
    group_end = -1
    for start, end, hit in ordered:
        if start != group_start:
            reach = max(reach, group_end)
            group_start, group_end = start, end
        if (reach >= end or group_end > end) and hit.target not in _UNWORKED:
            continue
        kept.append((start, end, hit))
    return kept


def _system_call_bodies(script: str, *, prefixed: bool = False) -> list[str]:
    """The first quoted argument of each ``os.system``, ``os.popen`` or ``subprocess`` call.

    The argument runs to the first quote of its kind that no backslash
    escapes. With no such quote it runs to the last quote of its kind in the
    text, where any earlier one is escaped; that is what the pattern this
    replaces matched after backtracking, so no argument is lost. Each call
    is read forward once, and reading resumes after its argument, so the
    cost is linear in the length of the text.
    """
    last = {quote: script.rfind(quote) for quote in "'\""}
    found: list[str] = []
    at = 0
    pattern = _PREFIXED_SYSTEM_CALL if prefixed else _SYSTEM_CALL
    while (call := pattern.search(script, at)) is not None:
        quote = call.group(1)
        start = at = call.end()
        if last[quote] < start:
            continue
        close = _unescaped(script, start, quote)
        if close < 0:
            close = last[quote]
        found.append(script[start:close])
        at = close + 1
    return found


def _unescaped(text: str, start: int, quote: str) -> int:
    """The index of the first ``quote`` at or after ``start`` no backslash escapes, or -1."""
    index = start
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            index += 2
        elif char == quote:
            return index
        else:
            index += 1
    return -1


def _embedded(
    script: str, source: str | None = None, *, parsed: _ParsedProgram | None = None
) -> tuple[list[str], bool]:
    """The commands Python program text hands to a process, and whether text was left unread.

    ``script`` has its comments removed for the pattern reading. Python's own
    parser reads ``source``, the text as written, when it is given.
    """
    commands, unread = _ast_commands(script if source is None else source, parsed)
    # Text Python cannot parse has only this reading, so it reads string prefixes too.
    found = _system_call_bodies(script, prefixed=commands is None)
    for match in _ARGV_LIST.finditer(script):
        head = match.group("head")
        if not any(token in head for token in ("subprocess", "os.exec", "Popen", "execv")):
            continue
        words = _QUOTED.findall(match.group("body"))
        if words:
            found.append(_Listed(shlex.join(words)))
    # A second reading of the same call must not spend the shell budget twice,
    # so each command the first reading found stands for one found by the
    # second. Separate calls with the same text still spend it separately.
    counted = Counter((type(command), command) for command in found)
    for command in commands or ():
        if counted[type(command), command]:
            counted[type(command), command] -= 1
        else:
            found.append(command)
    return found, unread
