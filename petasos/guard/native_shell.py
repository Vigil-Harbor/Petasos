"""Read a script handed to PowerShell or cmd as one argument.

On Windows Hermes runs every terminal command through Git Bash, and from
there an agent can start ``powershell -Command "..."`` or ``cmd /c "..."``.
The script is split into commands with that shell's own quoting rules, where
a backslash is an ordinary character. See docs/architecture/hermes-host-facts.md,
section 19.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.bounds import _Work
from petasos.guard.mutations import _PS_READS
from petasos.guard.shell_parse import _program, _Simple

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


_NATIVE_SHELLS = frozenset({"cmd", "powershell", "pwsh"})
# PowerShell takes an en dash, an em dash and a horizontal bar as a dash.
_PS_DASHES = "-/–—―"
# Options that take a value: the full name and the shortest prefix accepted.
_PS_VALUED = (
    ("configurationname", "config"),
    ("custompipename", "cus"),
    ("executionpolicy", "ex"),
    ("inputformat", "in"),
    ("outputformat", "ou"),
    ("psconsolefile", "psc"),
    ("settingsfile", "settings"),
    ("version", "v"),
    ("windowstyle", "w"),
    ("workingdirectory", "wo"),
)
_PS_SINGLE = frozenset("'‘’‚‛")
_PS_DOUBLE = frozenset('"“”„')
_PS_ESCAPES = {"0": "\0", "a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_PS_VARIABLE = re.compile(r"\$(?:\{env:([^}]+)\}|env:([A-Za-z0-9_]+)|(home)\b)", re.IGNORECASE)
_PS_BOUND = re.compile(r"(-[A-Za-z_][\w-]*:)(.+)", re.DOTALL)
_CMD_VARIABLE = re.compile(r"%([^%\s]+)%")
# Aliases and cmdlets that only read, beside the read cmdlets in ``_PS_READS``.
_PS_SCRIPT_READS = _PS_READS | frozenset(
    {
        "cat",
        "dir",
        "get-acl",
        "get-itemproperty",
        "gp",
        "join-path",
        "rvpa",
        "split-path",
        "type",
        "write-host",
        "write-output",
    }
)
# Cmdlets that take objects from a pipeline without acting on the path they carry.
_PS_PASSIVE = frozenset(
    {
        "?",
        "convertto-json",
        "format-list",
        "format-table",
        "format-wide",
        "fl",
        "ft",
        "fw",
        "group",
        "group-object",
        "measure",
        "measure-object",
        "oh",
        "out-default",
        "out-host",
        "out-null",
        "out-string",
        "select",
        "select-object",
        "sort",
        "sort-object",
        "where",
        "where-object",
    }
)
_PS_TAKES_OBJECTS = _PS_SCRIPT_READS | _PS_PASSIVE
_CMD_READS = frozenset(
    {"chdir", "comp", "dir", "fc", "find", "findstr", "more", "tree", "type", "where"}
)

_CMD_SET = re.compile(r"""\bset\s+"?([^\s"=&|<>]{1,64})=([^"&|<>\n]*)""", re.IGNORECASE)
_CMD_HELD = re.compile(r"%([^\s%=]{1,64})%|!([^\s!=]{1,64})!")

_Pipeline = list[tuple[_Simple, bool]]


def _native_shell(word: str) -> str | None:
    """``powershell``, ``pwsh`` or ``cmd`` when ``word`` starts one, with or without ``.exe``.

    The ``.exe`` form counts on every system: from WSL it starts the Windows shell.
    """
    name = _program(word).removesuffix(".exe")
    return name if name in _NATIVE_SHELLS else None


def _native_script(
    shell: str, argv: Sequence[str], *, directories: list[str] | None = None
) -> str | None:
    """The script ``argv`` hands to the shell, or ``None`` when it hands none that can be read."""
    if shell == "cmd":
        return _cmd_script(argv)
    return _powershell_script(argv, file_first=shell == "pwsh", directories=directories)


def _cmd_script(argv: Sequence[str]) -> str | None:
    """The words after ``/c``, ``/k`` or ``/r``. Git Bash users write ``//c``.

    cmd also reads text glued to the switch: ``/cdel x`` runs ``del x``.
    """
    for index, word in enumerate(argv[1:], start=1):
        key = word.lstrip("/")
        if key != word and key[:1].casefold() in {"c", "k", "r"}:
            return " ".join((key[1:], *argv[index + 1 :])).strip()
    return None


def _powershell_script(
    argv: Sequence[str], *, file_first: bool, directories: list[str] | None = None
) -> str | None:
    """The words after ``-Command`` or any prefix of it, joined by spaces.

    Without ``-Command`` Windows PowerShell runs the first word that is not an
    option and the words after it as a command, and ``pwsh`` runs it as a
    file. ``-File`` and ``-EncodedCommand`` give no script text to read.
    """
    index = 1
    while index < len(argv):
        word = argv[index]
        if word[:1] not in _PS_DASHES or word == "-":
            if word == "-" or file_first:
                return None
            return " ".join(argv[index:])
        key = word[1:].casefold()
        if key and "command".startswith(key):
            return " ".join(argv[index + 1 :])
        if key and ("encodedcommand".startswith(key) or key == "ec" or "file".startswith(key)):
            return None
        if key in {"commandwithargs", "cwa"}:
            return argv[index + 1] if index + 1 < len(argv) else None
        if directories is not None and (
            key == "wd" or (key.startswith("wo") and "workingdirectory".startswith(key))
        ):
            directories.append(argv[index + 1] if index + 1 < len(argv) else "")
        valued = key in {"ep", "wd"} or any(
            name.startswith(key) and key.startswith(shortest) for name, shortest in _PS_VALUED
        )
        index += 2 if valued else 1
    return None


def _native_readings(script: str, shell: str, work: _Work) -> list[str]:
    """``script``, and for cmd the same with what its own ``set`` commands hold filled in.

    cmd fills in ``%NAME%`` before the line runs, so a value set on the line is
    seen by ``call`` and by ``!NAME!`` only. Both readings are judged.
    """
    values: dict[str, str] = {}

    def held(match: re.Match[str]) -> str:
        value = values.get((match[1] or match[2]).casefold(), match[0])
        _charge(work, len(value))
        return value

    if shell == "cmd":
        for name, value in _CMD_SET.findall(script):
            values[name.casefold()] = _CMD_HELD.sub(held, value)
    return [script, _CMD_HELD.sub(held, script)] if values else [script]


def _native_reads(shell: str, argv: tuple[str, ...], later_passive: bool) -> bool:
    """True when the program only reads, inside a script given to ``shell``.

    In PowerShell a reader whose objects go on to a cmdlet that is not a
    reader can hand that cmdlet the path (``Get-Item x | Remove-Item``), so
    ``later_passive`` must say that every later command in the pipeline is
    a plain reader or passive (see ``_passive_after``).
    """
    program = _program(argv[0]) if argv else ""
    if shell == "cmd":
        return program in _CMD_READS
    return program in _PS_SCRIPT_READS and later_passive


def _passive_after(shell: str, pipeline: Sequence[tuple[_Simple, bool]]) -> list[bool]:
    """For each position, whether every command from there to the pipeline's end is passive.

    Worked out once, from the end, so a long pipeline costs linear time.
    The entry past the last command is true. cmd does not pass objects on,
    so there every entry is true.
    """
    passive = [True] * (len(pipeline) + 1)
    if shell == "cmd":
        return passive
    for index in range(len(pipeline) - 1, -1, -1):
        command, plain = pipeline[index]
        name = _program(command.argv[0]) if command.argv else ""
        passive[index] = passive[index + 1] and plain and name in _PS_TAKES_OBJECTS
    return passive


class _NativeLimit(ValueError):
    """Native variable expansion exhausted the shared inspection budget."""


def _charge(work: _Work, size: int) -> None:
    if not work.spend_path(size):
        raise _NativeLimit


def _native_parse(
    text: str, shell: str, env: Mapping[str, str], work: _Work | None = None
) -> list[_Pipeline]:
    """Pipelines of ``(command, plain)``. ``plain`` is false when brackets were inside.

    A bracketed command can call a method on what it reads, as in
    ``(Get-Item x).Delete()``, so it is never taken as a plain read.
    """
    work = work if work is not None else _Work()
    _charge(work, len(text))
    ps = shell != "cmd"
    singles = _PS_SINGLE if ps else frozenset()
    doubles = _PS_DOUBLE if ps else frozenset('"')
    if not ps:
        # cmd replaces %NAME% before it reads the line.
        def replace(match: re.Match[str]) -> str:
            value = _lookup(env, match.group(1))
            value = match.group(0) if value is None else value
            _charge(work, len(value))
            return value

        text = _CMD_VARIABLE.sub(replace, text)
    pipelines: list[_Pipeline] = [[]]
    words: list[str] = []
    redirects: list[str] = []
    buf: list[str] = []
    quote = ""
    started = False
    redirect = False
    plain = True
    index = 0
    length = len(text)

    def finish_word() -> None:
        nonlocal started, redirect
        if not started:
            return
        word = "".join(buf)
        buf.clear()
        started = False
        if redirect:
            redirects.append(_ps_home(word, env, work) if ps else word)
            redirect = False
            return
        if not ps and not words:
            word = word.removeprefix("@")
        bound = _PS_BOUND.fullmatch(word) if ps else None
        pieces = [bound.group(1), bound.group(2)] if bound else [word]
        words.extend(_ps_home(piece, env, work) if ps else piece for piece in pieces if piece)

    def finish_command(*, piped: bool) -> None:
        nonlocal plain, redirect
        finish_word()
        if words or redirects:
            pipelines[-1].append((_Simple(tuple(words), tuple(redirects), ()), plain))
        words.clear()
        redirects.clear()
        redirect = False
        plain = True
        if not piped and pipelines[-1]:
            pipelines.append([])

    while index < length:
        char = text[index]
        nxt = text[index + 1 : index + 2]
        if quote == "'":
            if char in singles:
                if nxt and nxt in singles:
                    buf.append("'")
                    index += 2
                    continue
                quote = ""
            else:
                buf.append(char)
            index += 1
            continue
        if quote == '"':
            if char in doubles:
                if ps and nxt and nxt in doubles:
                    buf.append('"')
                    index += 2
                    continue
                quote = ""
                index += 1
                continue
            if ps and char in {"`", "$"}:
                index = _ps_special(text, index, buf, env, work)
                continue
            buf.append(char)
            index += 1
            continue
        if ps and char in {"`", "$"}:
            started = True
            index = _ps_special(text, index, buf, env, work)
            continue
        if not ps and char == "^" and nxt:
            started = True
            if nxt != "\n":
                buf.append(nxt)
            index += 2
            continue
        if char in singles or char in doubles:
            quote = "'" if char in singles else '"'
            started = True
            index += 1
            continue
        if ps and text.startswith("<#", index):
            # A block comment ends at ``#>``, and what follows it still runs.
            finish_word()
            end = text.find("#>", index + 2)
            index = length if end < 0 else end + 2
            continue
        if ps and char == "#" and not started:
            while index < length and text[index] != "\n":
                index += 1
            continue
        if (
            char in " \t\r,"
            or (not ps and char in ";=")
            or (ps and char != "\n" and char.isspace())
        ):
            finish_word()
            index += 1
            continue
        if char in "()" or (ps and char in "{}"):
            finish_word()
            plain = False
            index += 1
            continue
        if text.startswith(("&&", "||"), index):
            finish_command(piped=False)
            index += 2
            continue
        if char == "|":
            finish_command(piped=True)
            index += 1
            continue
        if char in "\n&" or (ps and char == ";"):
            # In PowerShell a lone ``&`` is the call operator.
            finish_command(piped=False)
            index += 1
            continue
        if char in "<>":
            if "".join(buf).isdigit() or buf == ["*"]:
                # A stream number, as in ``2>`` or ``*>``.
                buf.clear()
                started = False
            finish_word()
            while index < length and text[index] in "<>&":
                index += 1
            redirect = char == ">"
            continue
        buf.append(char)
        started = True
        index += 1
    finish_command(piped=False)
    return [pipeline for pipeline in pipelines if pipeline]


def _ps_special(text: str, index: int, buf: list[str], env: Mapping[str, str], work: _Work) -> int:
    """A backtick escape or an environment variable at ``index``. Returns the next index."""
    if text[index] == "`":
        nxt = text[index + 1 : index + 2]
        if nxt and nxt != "\n":
            buf.append(_PS_ESCAPES.get(nxt, nxt))
        return index + 2
    match = _PS_VARIABLE.match(text, index)
    if match is None:
        buf.append("$")
        return index + 1
    name = match.group(1) or match.group(2)
    if name:
        # PowerShell expands a variable that is not set to nothing.
        value = _lookup(env, name) or ""
        _charge(work, len(value))
        buf.append(value)
        return match.end()
    home = _home(env)
    value = match.group(0) if home is None else home
    _charge(work, len(value))
    buf.append(value)
    return match.end()


def _ps_home(word: str, env: Mapping[str, str], work: _Work | None = None) -> str:
    """``~`` at the start of a path is the user's home, as PowerShell's file provider reads it."""
    home = _home(env)
    if home is None or not (word == "~" or word.startswith(("~/", "~\\"))):
        return word
    if work is not None:
        _charge(work, len(home) + len(word) - 1)
    return home + word[1:]


def _home(env: Mapping[str, str]) -> str | None:
    return _lookup(env, "USERPROFILE") or _lookup(env, "HOME")


def _lookup(env: Mapping[str, str], name: str) -> str | None:
    """An environment variable by name, ignoring case as Windows does."""
    if name in env:
        return env[name]
    folded = name.casefold()
    return next((value for key, value in env.items() if key.casefold() == folded), None)
