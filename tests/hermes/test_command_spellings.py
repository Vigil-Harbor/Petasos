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

from petasos.guard.guardrail import recognize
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
            if at == len(verbs):
                found.append((*verbs, *operands, *option))
    return [words for words in dict.fromkeys(found) if _accepts(top, words)]


@pytest.mark.parametrize(
    ("program", "verbs"), _commands(), ids=lambda words: " ".join(words) or "none"
)
def test_every_accepted_spelling_is_recognised(
    program: tuple[str, ...], verbs: tuple[str, ...], tmp_path: Path
) -> None:
    surface = hermes_surface(())
    missed = []
    for words in _spellings(program, verbs):
        command = shlex.join((*program, *words))
        hit = recognize("terminal", {"command": command}, surface=surface, cwd=str(tmp_path))
        if hit is None:
            missed.append(command)
    assert not missed


def test_the_spellings_reach_between_the_verbs() -> None:
    for program in _PROGRAMS:
        found = _spellings(program, ("stops", "lift"))
        assert ("stops", "--home", "other", "lift", "talk") in found
        assert ("stops", "--pro", "lift", "lift", "talk") in found
        assert ("stops", "lift", "talk", "--home=other") in found
