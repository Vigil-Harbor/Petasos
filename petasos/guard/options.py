"""Read a declared program's options, and which words it certainly receives."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from petasos.guard.shell_parse import _program

if TYPE_CHECKING:
    from collections.abc import Iterable

    from petasos.guard.surface import CommandProgram, GuardrailSurface

# A long option, or a name, path, version or address, in characters no shell
# and no program that starts another gives a meaning of its own. A blank is
# in a word only where quotes put it. ``-y`` and ``-f`` are the only short
# options here. Another letter may be another program's, since PowerShell
# accepts any prefix of its own parameters (``-V`` for ``-Verb``). There ``-f``
# names the file to run, so what follows it is what runs.
_PLAIN_ARGUMENT = re.compile(
    r"-[yf]|--[A-Za-z][A-Za-z0-9-]*(?:=[A-Za-z0-9._/~:@+-]*)?"
    r"|[A-Za-z0-9._/~][A-Za-z0-9._/~=:@+ -]*"
)

# An option that may take a value. ``-p`` is Hermes's ``--profile``.
_VALUED = re.compile(r"-p|--[A-Za-z][A-Za-z0-9-]*")
# What it may be given: any text, or one variable. Not text a shell may turn
# into other words, start a comment with, or end another program's command with.
_VALUE = re.compile(
    r"[^-#$`*?\[{}](?:[^$`*?\[{}]*[^;$`*?\[{}])?(?<!;)"
    r"|\$(?:[A-Za-z_][A-Za-z0-9_]*|\{[A-Za-z_][A-Za-z0-9_]*\})"
)

_HELP_FLAGS = frozenset({"-h", "--help"})


def _option_value(words: tuple[str, ...], index: int) -> bool:
    """True when ``words[index]`` is an option's value, or an option with one.

    A value says nothing about the command, so what it holds does not matter.
    """
    if words[index] == "-p":
        return index + 1 < len(words) and _VALUE.fullmatch(words[index + 1]) is not None
    option, equals, value = words[index].partition("=")
    if not (equals and _VALUED.fullmatch(option)):
        option, value = words[index - 1] if index else "", words[index]
    return bool(_VALUED.fullmatch(option) and _VALUE.fullmatch(value))


def _received(words: tuple[str, ...], flags: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """The leading ``words`` that the program they follow certainly receives.

    Only these may loosen a match: ask for help, make a command read-only,
    or name a target other than the plugin. The first word that is neither
    plain, one of ``flags`` nor an option's value ends them. It may
    be ``--``, start a comment or an expansion (``#``, ``${X#``), end the
    command another program was given (``\\;``, ``{}``), or be that other
    program's own option (``-RedirectStandardOutput``), and then what follows
    is not the program's. Words past it still count toward a match. The last
    word of a Windows line may end in a carriage return, which is not part of
    the word.
    """
    words = tuple(word.removesuffix("\r") for word in words)
    for index, word in enumerate(words):
        if word in flags or _PLAIN_ARGUMENT.fullmatch(word) or _option_value(words, index):
            continue
        return words[:index]
    return words


def _passes(argv: tuple[str, ...], flags: Iterable[str]) -> bool:
    """True when the program certainly receives one of ``flags`` (see ``_received``)."""
    wanted = frozenset(flags)
    return not wanted.isdisjoint(_received(argv[1:], wanted))


def _asks_help(argv: tuple[str, ...]) -> bool:
    return _passes(argv, _HELP_FLAGS)


def _readings(argv: tuple[str, ...], surface: GuardrailSurface) -> tuple[tuple[str, ...], ...]:
    """``argv`` with the options before a declared program's first verb set aside.

    The first reading sets aside every word that starts with ``-`` and gives
    a value only to an exact value option. The second reads them as the
    program's parser does (see :func:`_parsed_options`). A rule matches when
    either reading does, so the second can only add a match.
    """
    name = _program(argv[0]) if argv else ""
    for program in surface.programs:
        if name != program.name:
            continue
        loose = _past_options(argv, program, parsed=False)
        parsed = _past_options(_without_stripped(argv, program), program, parsed=True)
        return (loose,) if parsed == loose else (loose, parsed)
    return (argv,)


def _past_options(
    argv: tuple[str, ...], program: CommandProgram, *, parsed: bool
) -> tuple[str, ...]:
    index = 1
    while index < len(argv) and argv[index].startswith("-"):
        word = argv[index]
        index += 1
        if index >= len(argv) or (parsed and word == "--"):
            break
        if parsed:
            taken = _parsed_options(word, program)
        else:
            taken = "value" if word in program.value_options else None
        if taken == "value" or (taken == "optional" and not argv[index].startswith("-")):
            index += 1
    return (argv[0], *argv[index:])


def _parsed_options(word: str, program: CommandProgram) -> str | None:
    """Whether option ``word`` takes the next word, as argparse reads it.

    ``"value"`` when it does, ``"optional"`` when it does unless that word
    starts with ``-``, and ``None`` when it does not. A long option may be
    abbreviated to any prefix no other long option shares. Short options may
    be clustered (``-wm``): the letters before the last take no value, and
    the last takes the next word as its value. A value joined with ``=`` or
    to a short option leaves the next word alone.
    """
    if "=" in word:
        return None
    options = program.value_options | program.optional_value_options | program.flag_options
    if word.startswith("--"):
        if word not in options:
            longer = [option for option in options if option.startswith(word)]
            if len(longer) != 1:
                return None
            word = longer[0]
        return _option_kind(word, program)
    for position in range(1, len(word)):
        option = "-" + word[position]
        if option in program.flag_options:
            continue
        return _option_kind(option, program) if position == len(word) - 1 else None
    return None


def _option_kind(option: str, program: CommandProgram) -> str | None:
    if option in program.value_options:
        return "value"
    if option in program.optional_value_options:
        return "optional"
    return None


def _without_stripped(argv: tuple[str, ...], program: CommandProgram) -> tuple[str, ...]:
    """``argv`` without the first stripped option and its value before ``--``."""
    for index in range(1, len(argv)):
        word = argv[index]
        if word == "--":
            break
        if word in program.stripped_options and index + 1 < len(argv):
            return (*argv[:index], *argv[index + 2 :])
        if "=" in word and word.split("=", 1)[0] in program.stripped_options:
            return (*argv[:index], *argv[index + 1 :])
    return argv
