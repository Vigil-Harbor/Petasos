"""Search predicates that can certainly exclude a protected file.

Anything outside this small shared subset of the tools' pattern languages
keeps the file in reach. No file contents are read to answer.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from petasos.guard.bounds import _Work

from petasos.guard.pipelines import _Spent


@dataclass(frozen=True)
class _Predicate:
    pattern: str
    mode: str = "regex"
    full: bool = False
    insensitive: bool = False

    def matches(self, text: str, work: _Work) -> bool | None:
        # Matching and compiling are paid for per candidate, not just per root.
        if not work.spend_path((len(self.pattern) + 1) * (len(text) + 1)):
            raise _Spent
        pattern = self.pattern
        if not all(" " <= char <= "~" for char in pattern + text):
            return None
        # The shell may still rewrite the word before the tool reads it: a variable,
        # a command substitution, a quoted string that starts with a dollar sign. Only a
        # dollar sign that ends the pattern is certainly the pattern's own.
        if "`" in pattern or "$" in pattern[:-1]:
            return None
        # Letters of either case are matched by the pattern as it was written: making
        # it lower case first would change a range such as ``[A-z]``.
        flags = re.IGNORECASE if self.insensitive else 0
        if self.mode == "literal":
            if self.insensitive:
                return pattern.casefold() in text.casefold()
            return pattern in text
        if self.mode in {"glob", "fd-glob"}:
            # Shell escapes, POSIX classes and malformed classes have other meanings.
            if any(char in pattern for char in "\\{}") or not _classes_known(pattern):
                return None
            try:
                for character_class in re.findall(r"\[[^]]*\]", pattern):
                    re.compile(character_class)
            except re.error:
                return None
            if self.mode == "fd-glob":
                # Overestimate separators: * may cross them, and **/ may take
                # zero directories. A non-match still certainly excludes.
                pattern = pattern.replace("**/", "*")
            return re.compile(fnmatch.translate(pattern), flags).match(text) is not None
        # A common, bounded subset of BRE/Emacs/Rust/Python regex syntax. In
        # particular, no groups, backreferences, dialect escapes or counted repeats.
        if any(char in pattern for char in "\\(){}|") or not _classes_known(pattern):
            return None
        if self.mode == "find-regex" and any(char in pattern for char in "+?"):
            return None
        # Multiple repeats, even optional ones, can make Python backtrack excessively.
        if sum(pattern.count(char) for char in "*+?") > 1:
            return None
        try:
            compiled = re.compile(pattern, flags)
        except re.error:
            return None
        match = compiled.fullmatch(text) if self.mode == "find-regex" else compiled.search(text)
        return match is not None


def _classes_known(pattern: str) -> bool:
    """Only simple, closed, positive classes shared by the tools are modelled."""
    rest = re.sub(r"\[[A-Za-z0-9_. /-]+\]", "", pattern)
    return "[" not in rest and "]" not in rest


@dataclass(frozen=True)
class _Search:
    program: str
    predicates: tuple[_Predicate, ...] = ()
    extensions: tuple[str, ...] = ()
    hidden: bool = True
    unsure: bool = False

    def reaches(self, relative: str, full: str | None, work: _Work) -> bool:
        if self.unsure:
            return True
        name = relative.rsplit("/", 1)[-1]
        results = [
            predicate.matches(full if predicate.full and full is not None else name, work)
            if not predicate.full or full is not None
            else None
            for predicate in self.predicates
        ]
        # Even a second understood predicate cannot exclude a file when some
        # syntax was not understood: it could alter how the expression combines.
        if None in results:
            return True
        if not self.hidden and any(piece.startswith(".") for piece in relative.split("/")):
            return False
        # fd's extension is a suffix after a dot, including multi-part ones.
        if self.extensions and not any(
            name.casefold().endswith("." + ext.casefold().lstrip(".")) for ext in self.extensions
        ):
            return False
        return all(results)


def _find_selection(words: Sequence[str], roots: Sequence[str]) -> _Search:
    predicates: list[_Predicate] = []
    index = 0
    while index < len(words):
        word = words[index]
        if word in {"-print", "-print0"} and index + 1 != len(words):
            # What stands after it has no say in what was already printed.
            return _Search("find", unsure=True)
        if word in roots or word in {"-H", "-L", "-P", "-a", "-and", "-print", "-print0"}:
            index += 1
            continue
        if word not in {
            "-name",
            "-iname",
            "-path",
            "-wholename",
            "-ipath",
            "-iwholename",
            "-regex",
            "-iregex",
        } or index + 1 == len(words):
            return _Search("find", unsure=True)
        predicates.append(
            _Predicate(
                words[index + 1],
                "find-regex" if word in {"-regex", "-iregex"} else "glob",
                word not in {"-name", "-iname"},
                word.startswith("-i"),
            )
        )
        index += 2
    return _Search("find", tuple(predicates))


def _fd_selection(
    words: Sequence[str],
    valued: frozenset[str],
    short_values: frozenset[str],
) -> _Search:
    pattern = ""
    mode = "regex"
    full = hidden = False
    case: bool | None = None
    unsure = positional = False
    extensions: list[str] = []
    options = True
    index = 0
    while index < len(words):
        word = words[index]
        option, equals, value = word.partition("=")
        settings: list[tuple[str, str]] = []
        if options and word == "--":
            options = False
        elif options and word.startswith("--"):
            if option in valued:
                if not equals:
                    index += 1
                    value = words[index] if index < len(words) else ""
                settings.append((option, value))
            else:
                settings.append((option, ""))
        elif options and word.startswith("-"):
            for offset, char in enumerate(word[1:], 1):
                value = ""
                if char in short_values:
                    value = word[offset + 1 :]
                    if not value:
                        index += 1
                        value = words[index] if index < len(words) else ""
                settings.append(("-" + char, value))
                if char in short_values:
                    break
        elif not positional:
            pattern, positional = word, True
        for option, value in settings:
            if option in {"-H", "--hidden", "-u", "--unrestricted"}:
                hidden = True
            elif option == "--no-hidden":
                hidden = False
            elif option in {"-p", "--full-path"}:
                full = True
            elif option in {"-g", "--glob"}:
                mode = "glob"
            elif option in {"-F", "--fixed-strings", "--literal"}:
                mode = "literal"
            elif option == "--regex":
                mode = "regex"
            elif option in {"-s", "--case-sensitive"}:
                case = False
            elif option in {"-i", "--ignore-case"}:
                case = True
            elif option in {"-e", "--extension"}:
                extensions.append(value)
            elif option not in {
                "-C",
                "--base-directory",
                "--search-path",
                "-I",
                "--no-ignore",
                "-L",
                "--follow",
                "-0",
                "--print0",
                "--absolute-path",
                "--relative-path",
                "--ignore",
                "--no-follow",
                "--ignore-vcs",
                "--no-ignore-vcs",
                "--ignore-parent",
                "--no-ignore-parent",
                "--no-global-ignore-file",
                "--no-require-git",
                "--require-git",
            }:
                unsure = True
        index += 1
    if full and mode == "glob":
        mode = "fd-glob"
    unsure = (
        unsure
        or not positional
        or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", extension) for extension in extensions)
    )
    insensitive = not any(char.isupper() for char in pattern) if case is None else case
    return _Search(
        "fd", (_Predicate(pattern, mode, full, insensitive),), tuple(extensions), hidden, unsure
    )
