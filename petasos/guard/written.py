"""Write out the text a shell puts together, as far as the text itself says.

Each variable with one known value is replaced by it. Every other part gets a
mark, one private character that stands for what is not known, and a source
that says what it can draw on. ``unread`` judges the result.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from petasos.guard.decoded import decoded
from petasos.guard.shell_parse import (
    _closing,
    _parse,
    _program,
    _strip_wrappers,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from petasos.guard.bounds import _Work

# One private character stands for each part of a word that is not known.
# The first stands for text whose origin was not followed.
_FIRST_MARK = 0xE000
_LAST_MARK = 0xF8FF
_MARK = re.compile("[\ue000-\uf8ff]")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGNS = re.compile(r"(?<![\w$.{-])([A-Za-z_][A-Za-z0-9_]*)(\[[^\]\n]*\])?(\+?)=")
_USES = re.compile(r"\$\{?[#!]?([A-Za-z_][A-Za-z0-9_]*)")
_LOOP = re.compile(r"\bfor[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]+in[ \t]+([^;\n]*)")
_SPLIT = re.compile("[\\s'\"`;|&(){}<>$,=\\[\\]\ue000-\uf8ff]+")
_HEREDOC = re.compile(r"""<<(-?)[ \t]*(['"\\]?)([A-Za-z_][A-Za-z0-9_]*)""")
_WORD_ENDS = frozenset(" \t\n;|&()<>")
_ESCAPED_BYTES = re.compile(r"\\x[0-9A-Fa-f]{2}|\\u[0-9A-Fa-f]{4}|\\0?[0-7]{3}")
# A program that turns encoded or altered text back into readable text.
_DECODERS = frozenset({"base32", "base64", "basenc", "openssl", "uudecode", "xxd"})
_UNPACKERS = frozenset({"bunzip2", "bzcat", "gunzip", "uncompress", "unxz", "xzcat", "zcat"})
_PACKERS = frozenset({"bzip2", "gzip", "lz4", "xz", "zstd"})
_REWRITERS = _UNPACKERS | _PACKERS | {"rev", "tr"}
_DECODE_FLAGS = ("-d", "-D", "--d", "-r")
# The same in program text.
_DECODING = re.compile(
    r"fromhex|unhexlify|a2b_|b(?:16|32|64|85)decode|a85decode|decodebytes|rot_?13|decompress"
    r"|codecs\.decode|decode_base64|base64_decode|hex2bin|\batob\b|MIME::Base64|Base64\.decode"
    r"|FromBase64String|\bpack\(|\.pack\(|(?:'|\")(?:hex|base64)(?:'|\")|\bchr\(|fromCharCode"
)
# Substitutions inside one another, past which the text is reported as too deep.
_MOST_LEVELS = 12
# A ``printf`` format of plain text, escapes and whole strings.
_FORMAT = re.compile(r"%%|%(?P<left>-?)(?P<width>\d{0,9})(?P<kind>[bsq])|[^%]+")
_ESCAPE = re.compile(
    r"\\(?:0?(?P<octal>[0-7]{1,3})|x(?P<hex>[0-9A-Fa-f]{1,2})"
    r"|(?:u|U0{0,4})(?P<long>[0-9A-Fa-f]{1,4})|(?P<char>.))",
    re.DOTALL,
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}
_ESCAPES |= dict.fromkeys("abefvE", " ")
# Characters of format one ``printf`` is written out for.
_MOST_PRINTED = 200_000


@dataclass(frozen=True, slots=True)
class _Source:
    """Where a part of a word that is not known comes from.

    ``text`` is what it can draw on, or ``None`` for anything in the whole
    text. ``unset`` marks a variable nothing here sets, ``decoded`` the output
    of a decoder, and ``outside`` what a program prints that is not in the text.
    ``said`` is what a substitution prints, when that is certain.
    """

    text: str | None
    unset: bool = False
    decoded: bool = False
    outside: bool = False
    said: str | None = None


class _Lines:
    """Where each line of a text begins, to find the end of a here-document."""

    def __init__(self, text: str) -> None:
        self.starts: dict[tuple[str, bool], list[int]] = {}
        begin = 0
        for line in text.split("\n"):
            plain = line.rstrip("\r")
            self.starts.setdefault((plain, False), []).append(begin)
            self.starts.setdefault((plain.lstrip("\t"), True), []).append(begin)
            begin += len(line) + 1

    def find(self, tag: str, index: int, *, tabs: bool) -> int:
        """The first line at or after ``index`` that is ``tag``, or -1."""
        starts = self.starts.get((tag, tabs), [])
        at = bisect_left(starts, index)
        return starts[at] if at < len(starts) else -1


class _TooManyLevels(ValueError):
    """Substitutions inside one another, deeper than ``_MOST_LEVELS``."""


@dataclass(slots=True)
class _Text:
    """One text, its variables, and the marks that stand for what is not known."""

    text: str
    work: _Work
    sources: list[_Source] = field(default_factory=lambda: [_Source(None)])
    # Every value a variable is given, in order, with marks for unknown parts.
    values: dict[str, dict[str, None]] = field(default_factory=dict)
    elsewhere: Counter[str] = field(default_factory=Counter)
    settled: bool = False
    # Whether every ``"$@"`` was written out in a reading of its own (see ``functions``).
    given: bool = False
    # How many substitutions the text being read is inside.
    level: int = 0
    drawn: dict[tuple[str, int], _Source] = field(default_factory=dict)
    # The mark each source already has. Equal sources share one.
    marks: dict[_Source, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for match in _NAME.finditer(self.text):
            self.elsewhere[match.group()] += 1
        for match in _USES.finditer(self.text):
            self.elsewhere[match.group(1)] -= 1
        for match in _ASSIGNS.finditer(self.text):
            self.elsewhere[match.group(1)] -= 1
        for match in _LOOP.finditer(self.text):
            name = match.group(1)
            self.elsewhere[name] -= 1
            # Two values, so a loop variable is never written out as one.
            self.values.setdefault(name, {}).update({"": None, match.group(2): None})

    def mark(self, source: _Source) -> str:
        if source not in self.marks:
            if _FIRST_MARK + len(self.sources) > _LAST_MARK:
                return chr(_FIRST_MARK)
            self.marks[source] = chr(_FIRST_MARK + len(self.sources))
            self.sources.append(source)
        return self.marks[source]

    def source(self, mark: str) -> _Source:
        index = ord(mark) - _FIRST_MARK
        return self.sources[index] if index < len(self.sources) else self.sources[0]

    def written_out(self, *, latest: bool) -> str:
        """The text with each known variable's value in its place.

        ``latest`` uses the value set last, even where a variable has more
        than one, and leaves the rest as written. Otherwise only a variable
        with one value is written out, and every other expansion is a mark.
        """
        current: dict[str, str] = {}
        return self._read(self.text, current, latest=latest)

    def _inside(self, text: str, current: dict[str, str], *, latest: bool) -> str:
        """The text of a substitution or a here-document, written out.

        This is the one way down into nested text, so nothing goes deeper than
        ``_MOST_LEVELS``. A text that would is not read further.
        """
        if self.level >= _MOST_LEVELS:
            raise _TooManyLevels
        self.level += 1
        body = self._read(text, current, latest=latest)
        self.level -= 1
        return body

    def _read(
        self,
        text: str,
        current: dict[str, str],
        *,
        latest: bool,
        start: bool = True,
        comment: bool = False,
    ) -> str:
        """``text`` written out. ``start`` is false inside a word.

        A second ``#`` in a ``comment`` begins nothing new.
        """
        out: list[str] = []
        lines: _Lines | None = None
        quote = ""
        documents: list[tuple[str, bool]] = []
        index, length = 0, len(text)
        while index < length:
            char = text[index]
            if quote == "'":
                if char == "'":
                    quote = ""
                    out.append(char)
                    index += 1
                    continue
                if char == "$":
                    name, end = _simple_name(text, index)
                    value = self._value(name, current, latest=latest) if name else None
                    if value is not None:
                        out.append(value.replace("'", "'\\''"))
                        index = end
                        continue
                out.append(char)
                index += 1
                continue
            if char == "\\":
                name, end = _simple_name(text, index + 1)
                value = self._value(name, current, latest=latest) if name else None
                if value is not None:
                    # The backslash keeps this from the first reading only.
                    out.append(_as_word(value, quote))
                    index = end
                else:
                    out.append(text[index : index + 2])
                    index += 2
                start = False
                continue
            if char == quote:
                quote = ""
                out.append(char)
                index += 1
                continue
            if char == "$" or char == "`":
                piece, index = self._expansion(text, index, quote, current, latest=latest)
                out.append(piece)
                start = False
                continue
            if quote:
                out.append(char)
                index += 1
                continue
            if char in {"'", '"'}:
                quote = char
                out.append(char)
                index += 1
                start = False
                continue
            if start and char == "#" and not comment:
                # A comment has its own quotes. Its words are kept.
                end = text.find("\n", index)
                end = length if end < 0 else end
                rest = self._read(text[index + 1 : end], current, latest=latest, comment=True)
                out.append("#" + rest)
                index = end
                continue
            if start and (match := _ASSIGNS.match(text, index)):
                index = self._assign(text, match, out, current, latest=latest)
                start = False
                continue
            if char == "<" and text.startswith("<<", index) and not text.startswith("<<<", index):
                heredoc = _HEREDOC.match(text, index)
                if heredoc:
                    documents.append((heredoc.group(3), bool(heredoc.group(1))))
            elif char in "<>" and text.startswith("(", index + 1):
                end = _closing(text, index + 1)
                body = self._inside(text[index + 2 : end], current, latest=latest)
                if latest:
                    out.append(f"{char}({body})")
                else:
                    out.append(self.mark(self._output(body)))
                index = min(end + 1, length)
                start = False
                continue
            elif char == "<" and text.startswith("<<<", index):
                out.append("<<<")
                index += 3
                continue
            out.append(char)
            index += 1
            start = char in _WORD_ENDS or char in "{}"
            if char == "\n" and documents:
                lines = lines or _Lines(text)
                for tag, tabs in documents:
                    end = lines.find(tag, index, tabs=tabs)
                    if end < 0:
                        # It has no end, so its text is the rest and is read on from here.
                        break
                    # A document has its own quotes.
                    out.append(self._inside(text[index:end], current, latest=latest))
                    index = text.find("\n", end) + 1 or length
                    out.append(text[end:index])
                documents.clear()
        return "".join(out)

    def _assign(
        self,
        text: str,
        match: re.Match[str],
        out: list[str],
        current: dict[str, str],
        *,
        latest: bool,
    ) -> int:
        name = match.group(1)
        out.append(match.group())
        begin = match.end()
        if match.group(2) or text.startswith("(", begin):
            # An array: any word of the text may be in it.
            self.elsewhere[name] += 1
            return begin
        end = _word_end(text, begin)
        written = self._read(text[begin:end], current, latest=latest, start=False)
        out.append(written)
        # Its value, with marks for what is not known.
        marked = written
        if latest and ("$" in written or "`" in written):
            marked = self._read(text[begin:end], current, latest=False, start=False)
        words = _parse("x " + marked)
        value = words[0].argv[1] if words and len(words[0].argv) > 1 else ""
        if match.group(3):
            value = current.get(name, "") + value
        current[name] = value
        if not self.settled:
            self.values.setdefault(name, {})[value] = None
        return end

    def _value(self, name: str, current: Mapping[str, str], *, latest: bool) -> str | None:
        """What ``$name`` is written out as, or ``None``."""
        value = current.get(name)
        if name == "IFS" and value is None:
            return " "
        if value is None and not latest and len(self.values.get(name, ())) == 1:
            value = next(iter(self.values[name]))
        if value is None:
            return None
        if not latest and (len(self.values.get(name, ())) != 1 or self.elsewhere[name] > 0):
            return None
        return value if self.work.spend_path(len(value)) else ""

    def _expansion(
        self, text: str, index: int, quote: str, current: dict[str, str], *, latest: bool
    ) -> tuple[str, int]:
        """What stands for the expansion at ``index``, and the index after it."""
        if text[index] == "`" or text.startswith("$(", index):
            if text[index] == "`":
                end = index + 1
                while end < len(text) and text[end] != "`":
                    end += 2 if text[end] == "\\" else 1
                # A backslash in front of a backquote opens one inside this one.
                inner = re.sub(r"\\([`$\\])", r"\1", text[index + 1 : end])
            else:
                end = _closing(text, index + 1)
                inner = text[index + 2 : end]
            after = min(end + 1, len(text))
            body = self._inside(inner, current, latest=latest)
            if latest:
                if text[index] == "`" and "\\" not in text[index:end]:
                    return f"`{body}`", after
                return f"$({body})", after
            return self.mark(self._output(body)), after
        name, after = _simple_name(text, index)
        if name:
            value = self._value(name, current, latest=latest)
            if value is not None:
                return _as_word(value, quote), after
            return text[index:after] if latest else self.mark(self._from(name)), after
        following = text[index + 1 : index + 2]
        if following == "{":
            end = text.find("}", index)
            end = len(text) if end < 0 else end
            after = min(end + 1, len(text))
            if latest:
                return text[index:after], after
            return self.mark(self._parameter(text[index + 2 : end])), after
        if following == "@" and self.given and not latest:
            return self.mark(_Source("")), index + 2
        if following in {"@", "*", "_"} or (following.isdigit() and following != "0"):
            return text[index : index + 2] if latest else chr(_FIRST_MARK), index + 2
        if following in {"?", "#", "$", "!", "-", "0"}:
            return text[index : index + 2] if latest else self.mark(_Source("")), index + 2
        if following == "'" and not quote:
            end = index + 2
            while end < len(text) and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            end = min(end + 1, len(text))
            return text[index:end], end
        return "$", index + 1

    def _output(self, body: str) -> _Source:
        """What a substitution prints, or what that can draw on."""
        commands = _parse(body)
        piped = [command.argv for command in commands]
        said = None
        if not any(c.redirects or c.assignments or c.scope or not c.argv for c in commands):
            if all(command.ending == "|" for command in commands[:-1]):
                said = _piped_text(piped, self.work)
            elif all(_printed(argv) is not None for argv in piped):
                said = "\n".join("\n".join(_printed(argv) or ()) for argv in piped)
        if not _decodes_text(body):
            outside = any(argv and _printed(argv) is None for argv in piped)
            return _Source(body, outside=outside, said=said)
        return _Source(body, decoded=True) if said is None else _Source(said, said=said)

    def _from(self, name: str) -> _Source:
        """Where an unresolved ``$name`` may come from."""
        if self.elsewhere[name] > 0:
            return self.sources[0]
        values = self.values.get(name)
        if not values and name in self.work.named:
            return _Source("")
        if not values:
            # Its name is a hint: ``$HERMES_BIN`` is Hermes.
            return _Source(name.replace("_", " "), unset=True)
        known = (name, len(values))
        if known not in self.drawn:
            text = "\n".join(values)
            self.work.spend_path(len(text))
            self.drawn[known] = self.sources[0] if _MARK.search(text) else _Source(text)
        return self.drawn[known]

    def _parameter(self, inside: str) -> _Source:
        """``${...}`` with more than a name in it."""
        match = _NAME.match(inside)
        if inside.startswith("#"):
            return _Source("")
        if match is None:
            return _Source(None, unset=True)
        source = self._from(match.group())
        rest = inside[match.end() :]
        if rest.startswith("["):
            return self.sources[0]
        if source.text is None:
            return source
        altered = (
            rest[:1] in {"/", "^", ",", "@", "%", "#"} or re.match(r":[ \d]", rest) is not None
        )
        default = rest.lstrip(":")[:1] in {"-", "=", "+"}
        text = source.text + "\n" + rest.lstrip(":")[1:] if default else source.text
        self.work.spend_path(len(text))
        return _Source(text, unset=altered or (source.unset and not default))


def _simple_name(text: str, index: int) -> tuple[str, int]:
    """The name in ``$NAME`` or ``${NAME}`` at ``index``, and the index after it."""
    if not text.startswith("$", index):
        return "", index
    braced = text.startswith("{", index + 1)
    match = _NAME.match(text, index + (2 if braced else 1))
    if match is None:
        return "", index
    if not braced:
        return match.group(), match.end()
    if text.startswith("}", match.end()):
        return match.group(), match.end() + 1
    return "", index


def _as_word(value: str, quote: str) -> str:
    """``value`` spelled so that a shell reads it back, split only at its blanks."""
    if quote:
        return re.sub(r'([\\"$`])', r"\\\1", value)
    return re.sub(r"""([\\"'$`;|&()<>#])""", r"\\\1", value.replace("\n", " "))


def _word_end(text: str, index: int) -> int:
    """The index just after the shell word that begins at ``index``."""
    quote = ""
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 2
            continue
        if quote != "'" and text.startswith("$(", index):
            index = _closing(text, index + 1) + 1
            continue
        if quote:
            if char == quote:
                quote = ""
        elif char in {"'", '"', "`"}:
            quote = char
        elif char in _WORD_ENDS:
            return index
        index += 1
    return len(text)


def _pieces(text: str) -> set[str]:
    """The words of ``text`` as a rule compares them, however they are quoted."""
    found: set[str] = set()
    readings = {text, re.sub(r"""['"\\]""", "", text)}
    if "\\" in text:
        # What ``printf`` and ``echo -e`` read as a blank or a control character.
        readings.add(re.sub(r"\\[abcefnrtv]", " ", text))
    for reading in readings:
        for word in _SPLIT.split(reading):
            if word:
                found.add(word.casefold())
                found.add(_program(word))
    return found


def _decodes(argv: tuple[str, ...]) -> bool:
    program = _program(argv[0]) if argv else ""
    if program == "openssl":
        return not {"-d", "-decrypt"}.isdisjoint(argv)
    if program in _UNPACKERS:
        return True
    if program in _PACKERS:
        return any(re.match(r"-[a-z]*d|--(?:de|un)compress", word) for word in argv[1:])
    return program in _DECODERS and any(word.startswith(_DECODE_FLAGS) for word in argv[1:])


def _decodes_text(text: str) -> bool:
    """True when what ``text`` prints is decoded or altered text rather than its own words."""
    if _DECODING.search(text):
        return True
    stripped = (_strip_wrappers(command.argv)[0] for command in _parse(text))
    commands = [argv for argv in stripped if argv]
    if any(_decodes(argv) for argv in commands):
        return True
    printed = bool(commands) and _program(commands[0][0]) in {"echo", "printf"}
    if printed and _ESCAPED_BYTES.search(text):
        return True
    return printed and any(_program(argv[0]) in _REWRITERS for argv in commands[1:])


def _printed(argv: tuple[str, ...]) -> list[str] | None:
    """The lines a plain ``echo`` or ``printf`` prints, or ``None`` when they are not certain."""
    program = _program(argv[0]) if argv else ""
    words = argv[1:]
    if any(_MARK.search(word) for word in words):
        return None
    if program == "echo":
        while words and re.fullmatch(r"-[neE]+", words[0]):
            words = words[1:]
        line = " ".join(words)
        read = _unescaped(line)
        # Some shells read ``\n`` here and some print it, so both are given.
        return None if read is None else list(dict.fromkeys((line, *read.split("\n"))))
    if program == "printf":
        words = words[1:] if words[:1] == ("--",) else words
        text = _formatted(words[0], words[1:]) if words else None
        return None if text is None else text.removesuffix("\n").split("\n")
    return None


def _piped_text(piped: list[tuple[str, ...]], work: _Work) -> str | None:
    """What a pipe prints when it starts from text the command holds, or ``None``."""
    said = _printed(piped[0]) if piped else None
    rest = piped if said is None else piped[1:]
    text = None if said is None else "\n".join(said)
    return decoded(text, rest, work.spend_path) if rest else text


def _unescaped(text: str, *, form: bool = False) -> str | None:
    """``text`` with its escapes read, or ``None`` when shells read one differently.

    ``form`` says it is a ``printf`` format, where ``\0`` takes two more digits
    in one shell and three in another.
    """
    if "\\" not in text:
        return text
    if "\\c" in text or (form and re.search(r"\\0[0-7]{3}", text)):
        return None

    def read(match: re.Match[str]) -> str:
        octal, code, char = match["octal"], match["hex"] or match["long"], match["char"]
        if char is not None:
            return _ESCAPES.get(char, match[0])
        value = int(octal, 8) if octal else int(code, 16)
        return chr(value) if 0 < value < 0xD800 else " "

    return _ESCAPE.sub(read, text)


def _formatted(form: str, given: tuple[str, ...]) -> str | None:
    """What ``printf`` prints, or ``None`` for a format that is not plain text and strings.

    The format is used again while arguments are left, as ``printf`` does.
    """
    parts = list(_FORMAT.finditer(form))
    if form.startswith("-") or sum(len(part[0]) for part in parts) != len(form):
        return None
    takes = sum(part["kind"] is not None for part in parts)
    rounds = max(1, -(-len(given) // takes)) if takes else 1
    if rounds * (len(form) + 1) > _MOST_PRINTED:
        return None
    texts = [_unescaped(part[0], form=True) if not part["kind"] else "" for part in parts]
    words = [_unescaped(word) for word in given]
    out: list[str] = []
    left = iter(zip(given, words, strict=True))
    for _ in range(rounds):
        for part, text in zip(parts, texts, strict=True):
            if part["kind"]:
                word, read = next(left, ("", ""))
                text = read if part["kind"] == "b" else word
                width = min(int(part["width"] or 0), 100)
                text = text and (text.ljust(width) if part["left"] else text.rjust(width))
            if text is None:
                return None
            out.append("%" if part[0] == "%%" else text)
    return "".join(out)


def assigned_names(text: str) -> set[str]:
    """The variables ``text`` may set."""
    if "=" not in text and "for" not in text and "read" not in text:
        return set()
    return set(_NAME.findall(_USES.sub(" ", text)))
