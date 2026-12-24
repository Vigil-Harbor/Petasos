"""Read shell words, redirects, and assignments."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace

# Programs and shell keywords that run the command written after them.
_WRAPPERS = frozenset(
    {
        "!",
        "builtin",
        "command",
        "do",
        "elif",
        "else",
        "env",
        "exec",
        "if",
        "nice",
        "nohup",
        "setsid",
        "stdbuf",
        "sudo",
        "then",
        "time",
        "timeout",
        "until",
        "while",
        "{",
    }
)
# A wrapper option that takes the next word as its value.
_WRAPPER_VALUES = {
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "nice": frozenset({"-n"}),
    "sudo": frozenset({"-u", "-g"}),
    "timeout": frozenset({"-s", "-k"}),
}


_DQ_ESCAPED = frozenset({"$", "`", '"', "\\", "\n"})
# What the shell's reading gives a meaning of its own outside quotes: a blank,
# a line break, a quote, another backslash, a separator or a redirect.
_SHELL_SPECIAL = frozenset(" \t\n'\"\\;|&()`<>")
_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".com")
_HEREDOC_OPEN = re.compile(r"""<<(-?)[ \t]*(['"]?)([A-Za-z_][A-Za-z0-9_]*)\2""")


_SHELLS = frozenset({"ash", "bash", "dash", "ksh", "sh", "zsh"})
# ``find`` starts the words after one of these as a command.
_FIND_LAUNCHES = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
# What stands before the folders ``find`` starts in. ``-f`` names one on macOS.
_FIND_OPTION = re.compile(r"-(?:[EHLPXdfsx]+|O.*|-)$")


class _HereString(str):
    """The word after ``<<<``: what the command reads, not one of its arguments."""

    __slots__ = ()


class _Input(str):
    """The word after ``<``: a file the shell opens to read, whatever the program is."""

    __slots__ = ()


@dataclass(frozen=True, slots=True)
class _Simple:
    argv: tuple[str, ...]
    redirects: tuple[str, ...]
    assignments: tuple[tuple[str, str], ...]
    ending: str = ""
    scope: str = ""
    # The files standard input is read from. They are among ``argv`` as well.
    inputs: tuple[str, ...] = ()
    # The text of each here-document whose substitutions the shell carries out.
    documents: tuple[str, ...] = ()
    # On an opening parenthesis: ``>( )``, which reads what is written to it.
    feeds: bool = False


def _strip_wrappers(
    argv: tuple[str, ...], *, directories: list[str] | None = None
) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
    assignments: list[tuple[str, str]] = []
    # An index, not a shorter copy per word: a long chain of wrappers stays linear.
    index = 0
    while index < len(argv):
        name, value, consumed = _assignment(argv[index])
        if consumed:
            if name is not None and value is not None:
                assignments.append((name, value))
            index += 1
            continue
        program = _program(argv[index])
        if program not in _WRAPPERS:
            break
        index += 1
        valued = _WRAPPER_VALUES.get(program, frozenset())
        while index < len(argv) and argv[index].startswith("-") and argv[index] != "-c":
            flag = argv[index]
            index += 1
            if program == "env" and directories is not None:
                if flag in {"-C", "--chdir"}:
                    directories.append(argv[index] if index < len(argv) else "")
                elif flag.startswith("--chdir="):
                    directories.append(flag.partition("=")[2])
                elif flag.startswith("-C"):
                    directories.append(flag[2:])
            if flag in valued and index < len(argv):
                index += 1
        if program == "timeout" and index < len(argv):
            # The duration.
            index += 1
    return argv[index:], tuple(assignments)


def _assignment(word: str) -> tuple[str | None, str | None, bool]:
    if not word or word.startswith("-") or "=" not in word:
        return None, None, False
    name, value = word.split("=", 1)
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return None, None, False
    return name, value, True


def _program(token: str) -> str:
    # A word with no separator is its own base name on every system.
    plain = "/" not in token and "\\" not in token and ":" not in token
    base = (token if plain else os.path.basename(token)).casefold()
    # Windows runs "hermes.exe" and "hermes" as the same program. Elsewhere
    # the suffix is part of the name of some other program.
    if os.name == "nt" and base.endswith(_EXECUTABLE_SUFFIXES):
        base = base.rsplit(".", 1)[0]
    if base.startswith("pip"):
        return "pip"
    if base.startswith("python"):
        return "python"
    return base


def _spelled(
    text: str, *, comment_aware: bool = False, older_bash: bool = False
) -> list[tuple[_Simple, _Simple | None]]:
    """Each command as the shell reads it, with its Windows-path spelling when that differs.

    A shell drops an unquoted backslash, so ``C:\\Tools\\hermes.exe`` names
    ``C:Toolshermes.exe`` and ``C:/x/conf\\ig.yaml`` names ``C:/x/config.yaml``.
    The spelling keeps the separators of a drive-letter word, for a native
    path that reaches Windows without a shell, as program text's argument
    lists do. A folder name need not start with a letter, so a folder whose
    name starts with a dot (``C:\\Users\\x\\.hermes``) and a step up
    (``\\..``) are read as Windows reads them. Callers check it as well and
    keep any match: it may add a match, never remove one. A backslash
    before a character in ``_SHELL_SPECIAL`` is read as the shell reads it,
    so both parses hold the same commands and words in the same order.
    """
    shell = _parse(text, comment_aware=comment_aware, older_bash=older_bash)
    if "\\" not in text or ":" not in text:
        return [(command, None) for command in shell]
    spelled = _parse(text, drive_paths=True, comment_aware=comment_aware, older_bash=older_bash)
    if len(spelled) != len(shell):
        return [(command, None) for command in shell]
    return [(s, None if d == s else d) for s, d in zip(shell, spelled, strict=True)]


def _parse(
    text: str, *, drive_paths: bool = False, comment_aware: bool = False, older_bash: bool = False
) -> list[_Simple]:
    """Shell words, redirects and assignments, as a POSIX shell reads them.

    ``drive_paths`` keeps a backslash in a word that starts with a drive
    letter, unless the character after it is in ``_SHELL_SPECIAL``. Use it
    only through ``_spelled``. The additional ``comment_aware`` reading skips
    comments and here-document bodies. A ``<<`` inside arithmetic is a shift,
    so nothing after it is skipped as a body. It also reads ``$'…'`` and
    ``$"…"`` as Bash does: the dollar is part of the quoting, and a backslash
    inside ``$'…'`` escapes. The default keeps every word and reads those two
    as a shell without them does, so each shell's reading is checked.
    ``older_bash`` decodes ``$'…'`` as Bash 3.2, macOS's ``/bin/bash``, does.
    """
    commands: list[_Simple] = []
    words: list[str] = []
    redirects: list[str] = []
    buf: list[str] = []
    quote = ""
    started = False
    redirect = False
    here = False
    inputs: list[str] = []
    reads = False
    opens = False
    document: bool | None = None
    # The word that ends each, the two ways to read it, and the command it is for.
    documents: list[tuple[str, bool, bool, int]] = []
    # Open parentheses in the comment-aware reading. True marks a ``((`` pair,
    # inside which ``<<`` is a shift and opens no here-document.
    parens: list[bool] = []
    arithmetic = 0
    paired = -1
    # Open brackets of a ``$[ ]``, counted so a subscript does not close it.
    bracket = 0
    # Where the last unquoted dollar sits. Only that dollar opens ``$[``,
    # ``$'`` or ``$"``; one that was quoted or escaped is an ordinary character.
    dollar = -1
    # Whether any part of the word being read was quoted or escaped.
    literal = False
    index = 0
    length = len(text)

    def finish_word() -> None:
        nonlocal redirect, reads, started, document, literal, here
        if not started:
            return
        word = "".join(buf)
        buf.clear()
        started = False
        quoted, literal = literal, False
        if document is not None:
            documents.append((word, document, quoted, len(commands)))
            document = None
            return
        if redirect:
            redirects.append(word)
            redirect = False
            return
        if reads:
            inputs.append(word)
            reads = False
            word = _Input(word) if opens else word
        words.append(_HereString(word) if here else word)
        here = False

    def finish_command(ending: str = "") -> None:
        nonlocal redirect, reads
        finish_word()
        if words or redirects:
            assignments, argv = _leading_assignments(words)
            commands.append(
                _Simple(
                    tuple(argv),
                    tuple(redirects),
                    tuple(assignments),
                    ending,
                    inputs=tuple(inputs),
                )
            )
        else:
            if commands and commands[-1].scope == ")":
                # ``(cat) <<EOF``: the group reads it.
                for at, (tag, tabs, quoted, owner) in enumerate(documents):
                    if owner == len(commands):
                        documents[at] = (tag, tabs, quoted, owner - 1)
            if commands and commands[-1].scope == ")" and not commands[-1].ending:
                # What follows a closing parenthesis: a pipe, or the end of its command.
                commands[-1] = replace(commands[-1], ending=ending or "\n")
            if ending in {"&", "|"}:
                # A background separator or a pipe can follow a closing subshell with
                # no simple command between them. Keep its effect on the parent list.
                commands.append(_Simple((), (), (), ending))
        words.clear()
        redirects.clear()
        inputs.clear()
        redirect = False
        reads = False

    while index < length:
        char = text[index]
        if quote:
            if char == quote:
                quote = ""
                index += 1
                continue
            # Inside double quotes a backslash escapes only these characters.
            # Before anything else the shell keeps it, as in "C:\Users\name".
            if quote == '"' and char == "\\" and text[index + 1 : index + 2] in _DQ_ESCAPED:
                if text[index + 1] != "\n":
                    buf.append(text[index + 1])
                index += 2
                continue
            buf.append(char)
            index += 1
            continue
        if comment_aware and char == "#" and not started:
            # ``started`` also remembers an empty quote or an escaped hash:
            # neither can open a comment, even when the word starts with #.
            end = text.find("\n", index)
            index = length if end < 0 else end
            continue
        if char == "\\" and index + 1 < length:
            nxt = text[index + 1]
            # The Windows-path reading of a pasted drive path keeps its
            # separators rather than joining its parts. The character after
            # a kept backslash is an ordinary one, which the loop adds to
            # the word on its next turn.
            if (
                drive_paths
                and len(buf) >= 2
                and buf[0].isalpha()
                and buf[1] == ":"
                and nxt not in _SHELL_SPECIAL
            ):
                buf.append(char)
                index += 1
                continue
            if nxt != "\n":
                started = True
                literal = True
                buf.append(nxt)
            elif dollar >= 0 and dollar == index - 1:
                # The shell removes a backslash-newline before it reads the
                # word, so the dollar still stands next to what follows.
                dollar = index + 1
            index += 2
            continue
        if char in {"'", '"'}:
            started = True
            literal = True
            if comment_aware and dollar == index - 1 and buf and buf[-1] == "$":
                buf.pop()
                if char == "'":
                    # Bash finds the closing quote first, a backslash taking
                    # the character after it, and decodes what lies between.
                    close = _ansi_c_close(text, index + 1)
                    end = length if close < 0 else close
                    buf.append(_ansi_c_text(text[index + 1 : end], older=older_bash))
                    index = end + 1
                    continue
            quote = char
            index += 1
            continue
        if char in {" ", "\t"}:
            finish_word()
            index += 1
            continue
        if char == "\n":
            finish_command()
            index += 1
            for tag, tabs, quoted, owner in documents:
                body: list[str] = []
                while index < length:
                    line, index = _document_line(text, index, joined=not quoted)
                    if (line.lstrip("\t") if tabs else line) == tag:
                        break
                    body.append(line)
                if body and not quoted and owner < len(commands):
                    reader = commands[owner]
                    held = (*reader.documents, "\n".join(body))
                    commands[owner] = replace(reader, documents=held)
            documents.clear()
            continue
        if text.startswith("&&", index) or text.startswith("||", index):
            finish_command(text[index : index + 2])
            index += 2
            continue
        if char in {";", "|", "&", "(", ")", "`"}:
            feeds = char == "(" and redirect and not started
            finish_command(char)
            if char in {"(", ")"}:
                commands.append(_Simple((), (), (), scope=char, feeds=feeds))
                if comment_aware and index != paired:
                    following = _joined(text, index + 1)
                    double = text[following : following + 1] == char
                    if char == "(":
                        parens.append(double)
                        if double:
                            arithmetic += 1
                            paired = following
                    elif parens and not parens[-1]:
                        parens.pop()
                    elif parens and double:
                        parens.pop()
                        arithmetic -= 1
                        paired = following
                    elif parens:
                        # One closer for a pair: these were two nested subshells.
                        parens[-1] = False
                        arithmetic -= 1
            index += 1
            continue
        if char in {">", "<"}:
            finish_word()
            operator, index = _operator(text, index)
            heredoc = operator.startswith("<<")
            if (
                comment_aware
                and heredoc
                and not operator.startswith("<<<")
                and not arithmetic
                and not bracket
            ):
                document = operator.startswith("<<-")
            redirect = char == ">"
            here = operator.startswith("<<<")
            reads = operator in {"<", "<>"}
            opens = operator == "<"
            continue
        if comment_aware:
            # ``$[ ]`` is the older spelling of arithmetic.
            if char == "[" and (bracket or (dollar >= 0 and dollar == index - 1)):
                bracket += 1
            elif char == "]" and bracket:
                bracket -= 1
            elif char == "$":
                dollar = index
        started = True
        buf.append(char)
        index += 1
    if quote:
        finish_word()
    finish_command()
    return commands


def _find_starts(argv: tuple[str, ...]) -> list[str]:
    """The folders ``find`` starts in, which stand before its expression."""
    starts: list[str] = []
    words = iter(argv[1:])
    for word in words:
        if word == "-D":
            next(words, None)
        elif not _FIND_OPTION.match(word):
            if word.startswith(("-", "(", "!")):
                break
            starts.append(word)
    return starts or ["."]


def _quoted_substitutions(text: str) -> list[str]:
    """The commands in each ``$(...)`` and backquote pair inside double quotes.

    A comment's own quotes are not counted, so an apostrophe in one does not
    hide what comes after it.
    """
    found: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            index += 1
        elif quote and (char == "`" or text.startswith("$(", index)):
            begin = index + (1 if char == "`" else 2)
            end = text.find("`", begin) if char == "`" else _closing(text, begin - 1)
            index = len(text) if end < 0 else end
            found.append(text[begin:index])
        elif char == '"':
            quote = "" if quote else char
        elif char == "'" and not quote:
            quote = char
        elif char == "#" and not quote and (index == 0 or text[index - 1] in " \t\n;"):
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
        index += 1
    return found


def _closing(text: str, index: int) -> int:
    """The index of the ``)`` that closes the ``(`` at ``index``, or the text's length."""
    depth = 0
    quote = ""
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 1
        elif quote:
            quote = "" if char == quote else quote
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return len(text)


def _joined(text: str, index: int) -> int:
    """The index of the character the shell reads next, past any backslash-newline."""
    while text.startswith("\\\n", index):
        index += 2
    return index


def _operator(text: str, index: int) -> tuple[str, int]:
    """A redirection operator read from ``index`` as the shell reads it, and the index after it.

    The shell removes a backslash-newline before it reads an operator, so
    ``<\\`` and a newline followed by ``<`` is ``<<``.
    """
    chars: list[str] = []
    at = index
    while at < len(text) and text[at] in {">", "<", "&", "|"}:
        chars.append(text[at])
        index = at + 1
        at = _joined(text, index)
    operator = "".join(chars)
    if operator.startswith("<<") and text.startswith("-", at):
        return operator + "-", at + 1
    return operator, index


_ANSI_C_SIMPLE = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
_OCTAL = "01234567"
_HEX = "0123456789abcdefABCDEF"


def _digits(text: str, start: int, allowed: str, most: int) -> int:
    """The index after at most ``most`` characters of ``allowed`` from ``start``."""
    end = start
    while end < len(text) and end - start < most and text[end] in allowed:
        end += 1
    return end


def _ansi_c_byte(text: str, index: int) -> tuple[int, int] | None:
    """The byte a ``\\nnn`` or ``\\xHH`` at ``index`` stands for, and the index after it."""
    if not text.startswith("\\", index):
        return None
    start = index + 1
    base = 8
    end = _digits(text, start, _OCTAL, 3)
    if end == start and text.startswith("x", start):
        start += 1
        base = 16
        end = _digits(text, start, _HEX, 2)
    if end == start:
        return None
    return int(text[start:end], base) & 0xFF, end


def _ansi_c_escape(text: str, index: int, *, older: bool = False) -> tuple[str, int, bool]:
    """What the backslash escape at ``index`` inside ``$'…'`` stands for.

    Returns the text, the index after the escape, and whether the string ends
    there, as it does at a NUL. A run of byte escapes is read together, so a
    character written as its UTF-8 bytes is one character. An escape Bash
    does not know keeps its backslash. ``older`` reads ``\\c`` as Bash 3.2
    does: it takes one backslash, so a second starts the next escape, and
    ``\\c`` at the end stands for a backslash.
    """
    raw = bytearray()
    at = index
    while (byte := _ansi_c_byte(text, at)) is not None:
        value, at = byte
        if not value:
            return raw.decode("utf-8", "replace"), at, True
        raw.append(value)
    if raw:
        return raw.decode("utf-8", "replace"), at, False
    char = text[index + 1]
    if char in _ANSI_C_SIMPLE:
        return _ANSI_C_SIMPLE[char], index + 2, False
    if char in {"u", "U"}:
        end = _digits(text, index + 2, _HEX, 4 if char == "u" else 8)
        if end > index + 2:
            code = int(text[index + 2 : end], 16)
            if not code:
                return "", end, True
            if code <= 0x10FFFF:
                # A lone surrogate is not text a path or a command can hold.
                return ("\ufffd" if 0xD800 <= code <= 0xDFFF else chr(code)), end, False
    if char == "c" and index + 2 < len(text):
        operand = text[index + 2]
        end = index + 3
        if not older and operand == "\\" and text.startswith("\\", end):
            # ``\\c\\\\`` is one control escape: the pair stands for one backslash.
            end += 1
        code = 0x7F if operand == "?" and not older else ord(operand) & 0x1F
        # ``\\c@`` stands for NUL, which ends the string as ``\\0`` does.
        return chr(code) if code else "", end, not code
    if char == "c" and older:
        return "\\", index + 2, False
    return "\\" + char, index + 2, False


def _ansi_c_text(content: str, *, older: bool = False) -> str:
    """The text of a ``$'…'`` string, given what lies between its quotes."""
    pieces: list[str] = []
    index = 0
    while (at := content.find("\\", index)) >= 0 and at + 1 < len(content):
        pieces.append(content[index:at])
        decoded, index, ended = _ansi_c_escape(content, at, older=older)
        pieces.append(decoded)
        if ended:
            # A NUL ends the string; the rest of the quote is dropped.
            return "".join(pieces)
    pieces.append(content[index:])
    return "".join(pieces)


def _ansi_c_close(text: str, index: int) -> int:
    """The index of the quote that closes a ``$'…'`` read from ``index``, or -1."""
    while index < len(text):
        if text[index] == "\\":
            index += 2
        elif text[index] == "'":
            return index
        else:
            index += 1
    return -1


def _leading_assignments(
    words: list[str],
) -> tuple[list[tuple[str, str]], list[str]]:
    assignments: list[tuple[str, str]] = []
    index = 0
    while index < len(words):
        name, value, consumed = _assignment(words[index])
        if not consumed or name is None or value is None:
            break
        assignments.append((name, value))
        index += 1
    return assignments, words[index:]


def _continued(line: str) -> bool:
    """Whether the line ends in a backslash that no backslash before it escapes."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def _document_line(text: str, index: int, *, joined: bool) -> tuple[str, int]:
    """The here-document line that starts at ``index``, and the index after it.

    Under an unquoted delimiter the shell removes a backslash and the newline
    after it before it compares the line with the delimiter, so ``joined``
    reads such lines as one. A quoted delimiter keeps every line as written.
    """
    parts: list[str] = []
    length = len(text)
    while True:
        end = text.find("\n", index)
        if end < 0:
            end = length
        line = text[index:end]
        index = end + 1
        if not joined or not _continued(line) or index >= length:
            parts.append(line)
            return "".join(parts), index
        parts.append(line[:-1])


def _heredocs(text: str) -> list[tuple[str, str]]:
    """The opening line and the body of each here-document.

    A document with no closing line runs to the end of the text. The shell
    joins a command line over backslash-newline before it reads operators,
    so ``<\\`` and a newline then ``<`` opens a document. Joining can also
    pull a quoted ``<<`` into an opener, so the documents of the line-by-line
    reading are kept as well.
    """
    found = _document_scan(text, joined=False)
    if "\\\n" in text:
        seen = set(found)
        for item in _document_scan(text, joined=True):
            if item not in seen:
                seen.add(item)
                found.append(item)
    return found


def _document_scan(text: str, *, joined: bool) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    index = 0
    length = len(text)
    while index < length:
        opener, index = _document_line(text, index, joined=joined)
        opened = _HEREDOC_OPEN.search(opener)
        if opened is None:
            continue
        tag = opened.group(3)
        tabs = bool(opened.group(1))
        body: list[str] = []
        while index < length:
            line, index = _document_line(text, index, joined=not opened.group(2))
            if tabs:
                line = line.lstrip("\t")
            if line == tag:
                break
            body.append(line)
        found.append((opener, "\n".join(body)))
    return found


def _python_selector(argv: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    """Read interpreter options, stopping at code, a module or the first operand.

    Unknown options and missing required values leave the layout unreadable.
    Value-taking short options consume the rest of their word before another
    option letter can be interpreted.
    """
    index = 1
    while index < len(argv):
        word = argv[index]
        if not word.startswith("-") or word in {"-", "--"}:
            return "script", argv[index + (word == "--") :]
        if word == "--check-hash-based-pycs":
            if index + 1 >= len(argv):
                raise ValueError("missing interpreter option value")
            index += 2
            continue
        if word in {"--help", "--help-env", "--help-xoptions", "--help-all", "--version"}:
            return "", ()
        if word.startswith("--"):
            raise ValueError("unknown interpreter option")
        for at, letter in enumerate(word[1:], start=1):
            if letter in "cmWX":
                value = word[at + 1 :]
                rest = index + 1
                if not value:
                    if rest >= len(argv):
                        raise ValueError("missing interpreter option value")
                    value = argv[rest]
                    rest += 1
                if letter in "cm":
                    return letter, (value, *argv[rest:])
                index = rest
                break
            if letter not in "bBdEhiIOPqRsSuvVx?":
                raise ValueError("unknown interpreter option")
        else:
            index += 1
    return "", ()


def _python_module(argv: tuple[str, ...]) -> tuple[str, ...] | None:
    try:
        kind, words = _python_selector(argv)
    except ValueError:
        return None
    return words if kind == "m" else None


def _c_argument(argv: tuple[str, ...]) -> str | None:
    if argv and _program(argv[0]) == "python":
        kind, words = _python_selector(argv)
        return words[0] if kind == "c" else None
    for index, word in enumerate(argv[1:], start=1):
        if word == "--":
            return None
        short = word.startswith("-") and not word.startswith("--") and "c" in word[1:]
        if word == "-c" or short:
            if index + 1 < len(argv):
                return argv[index + 1]
            return None
    return None
