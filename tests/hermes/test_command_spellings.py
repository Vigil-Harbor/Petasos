"""The guard recognises every spelling of a Petasos command that its own parser accepts.

The spellings come from the parsers, so an option added to a command is tried here
without anybody writing it down.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import shlex
from typing import TYPE_CHECKING

import pytest

from petasos.guard.guardrail import CheckFailure, recognize
from petasos.guard.surface import library_rules
from petasos.hermes.commands import _parser, install_registered_cli
from petasos.hermes.guardrail import hermes_surface

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

# What a command needs after its verbs before its parser takes it.
_OPERANDS = {
    "config set": ("enabled", "false"),
    "scanner add": ("presidio",),
    "scanner remove": ("presidio",),
    "stops lift": ("talk",),
}


def _registered() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hermes petasos")
    install_registered_cli(parser)
    return parser


_PROGRAMS = {("petasos",): _parser, ("hermes", "petasos"): _registered}


def _commands() -> list[tuple[tuple[str, ...], tuple[str, ...]]]:
    """Each command of Petasos that has a rule: its program, and its verbs."""
    found = {
        (program, rule.words[len(program) :])
        for rule in library_rules()
        for program in _PROGRAMS
        if rule.words[: len(program)] == program
    }
    return sorted(found)


def _children(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _options(parser: argparse.ArgumentParser, verb: str) -> Iterator[tuple[str, ...]]:
    """Every way to write one option of ``parser``, and the end of the options."""
    yield ("--",)
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        for name in action.option_strings:
            # argparse takes any beginning of a long option that only one has.
            for spelled in (name[:end] for end in range(3, len(name) + 1)):
                if action.nargs == 0:
                    yield (spelled,)
                    continue
                yield (f"{spelled}=other",)
                # A bare word, a path, a blank, and the verb that comes next.
                for value in ("other", "./other", "an other", verb):
                    yield (spelled, value)


def _accepts(parser: argparse.ArgumentParser, words: tuple[str, ...]) -> bool:
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            parser.parse_args(list(words))
        except SystemExit:
            return False
    return True


def _spellings(program: tuple[str, ...], verbs: tuple[str, ...]) -> list[tuple[str, ...]]:
    top = _PROGRAMS[program]()
    operands = _OPERANDS.get(" ".join(verbs), ())
    levels = [top]
    for verb in verbs:
        if verb not in (children := _children(levels[-1])):
            return []
        levels.append(children[verb])
    found = [(*verbs, *operands)]
    for at, level in enumerate(levels):
        after = (*verbs[at:], *operands)
        for option in _options(level, verbs[at] if at < len(verbs) else "other"):
            found.append((*verbs[:at], *option, *after))
            found.append((*verbs[:at], *option, "--", *after))
            found.append((*verbs[:at], "--", *option, *after))
            if at == len(verbs):
                found.extend(
                    (*verbs, *operands[:end], *option, *operands[end:])
                    for end in range(1, len(operands) + 1)
                )
    return [words for words in dict.fromkeys(found) if _accepts(top, words)]


def test_the_spellings_reach_between_the_verbs() -> None:
    for program in _PROGRAMS:
        found = _spellings(program, ("stops", "lift"))
        assert ("stops", "--home", "other", "lift", "talk") in found
        assert ("stops", "--pro", "lift", "lift", "talk") in found
        assert ("stops", "lift", "talk", "--home=other") in found


def _separated(words: tuple[str, ...]) -> list[tuple[str, ...]]:
    """``words`` with ``--`` before one of them, and before each of them."""
    each = [(*words[:at], "--", *words[at:]) for at in range(len(words))]
    return [*each, tuple(part for word in words for part in ("--", word))]


def _kind(command: str, cwd: Path) -> str | None:
    surface = hermes_surface(())
    hit = recognize("terminal", {"command": command}, surface=surface, cwd=str(cwd))
    assert not isinstance(hit, CheckFailure)
    return None if hit is None else hit.kind


@pytest.mark.parametrize(
    ("program", "verbs"), _commands(), ids=lambda words: " ".join(words) or "none"
)
def test_every_accepted_spelling_answers_as_the_plain_one_does(
    program: tuple[str, ...], verbs: tuple[str, ...], tmp_path: Path
) -> None:
    plain = _kind(shlex.join((*program, *verbs, *_OPERANDS.get(" ".join(verbs), ()))), tmp_path)
    assert plain is not None
    said = {
        command: _kind(command, tmp_path)
        for words in _spellings(program, verbs)
        for command in [shlex.join((*program, *words))]
    }
    assert {command: kind for command, kind in said.items() if kind != plain} == {}


@pytest.mark.parametrize("start", ["petasos", "python -m petasos", "hermes petasos"])
@pytest.mark.parametrize(
    "verbs", ["config set", "config unset", "config edit", "scanner add", "stops lift"]
)
def test_a_separator_changes_nothing_on_any_python(start: str, verbs: str, tmp_path: Path) -> None:
    """Python 3.12 to 3.14 take ``--`` before a verb and 3.11 does not. The guard cannot
    know which one runs the command, so it does not matter which one runs this test."""
    words = (*verbs.split(), *_OPERANDS.get(verbs, ()))
    plain = _kind(f"{start} {shlex.join(words)}", tmp_path)
    assert plain is not None
    for spelled in _separated(words):
        assert _kind(f"{start} {shlex.join(spelled)}", tmp_path) == plain, spelled


def test_a_separator_changes_nothing_in_a_command_of_hermes(tmp_path: Path) -> None:
    for command in (
        "plugins disable petasos",
        "plugins remove petasos",
        "config set plugins.enabled []",
        "config edit",
        "profile use other",
        "gateway restart",
    ):
        plain = _kind(f"hermes {command}", tmp_path)
        assert plain is not None, command
        for spelled in _separated(tuple(command.split())):
            assert _kind(f"hermes {shlex.join(spelled)}", tmp_path) == plain, spelled


@pytest.mark.parametrize(
    "command",
    ["petasos config -- show", "petasos -- status", "hermes petasos config -- get enabled"],
)
def test_a_separator_makes_no_change_of_a_command_that_reads(command: str, tmp_path: Path) -> None:
    assert _kind(command, tmp_path) is None


def test_a_verb_repeated_behind_many_options_is_a_change(tmp_path: Path) -> None:
    """It would take long to read each of them as the verb."""
    assert _kind("petasos config" + " -x set" * 40 + " rules.x 1", tmp_path) is not None


def test_the_value_of_an_option_is_not_taken_for_the_verb(tmp_path: Path) -> None:
    """A protection switch is not read as an ordinary setting behind such a value."""
    for command in (
        "petasos config set --profile set enabled false",
        "petasos config --home set set enabled false",
    ):
        assert _kind(command, tmp_path) == "switch", command
