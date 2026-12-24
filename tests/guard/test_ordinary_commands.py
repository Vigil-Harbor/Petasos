"""Ordinary commands stay quiet, however their lines end."""

from pathlib import Path

import pytest

from petasos.guard.guardrail import recognize
from petasos.hermes.guardrail import hermes_surface
from tests.guard.ordinary_commands import GENERAL, HERMES, KNOWN_ASKS


def _asks(tmp_path: Path, commands: list[str]) -> list[str]:
    home = tmp_path / "hermes"
    config = str(home / "config.yaml")
    surface = hermes_surface((config,), roots=(str(home),))
    return [
        command
        for command in commands
        if recognize(
            "terminal",
            {"command": command},
            protected=(config,),
            surface=surface,
            package=(str(tmp_path / "pkg" / "petasos"),),
            environ={"HERMES_HOME": str(home), "HOME": str(tmp_path)},
            cwd=str(tmp_path / "work"),
        )
        is not None
    ]


def _continued(command: str, after: int) -> str:
    words = command.split(" ")
    return " ".join(words[:after]) + " \\\r\n  " + " ".join(words[after:]) + "\r\n"


def test_ordinary_hermes_commands_do_not_ask(tmp_path: Path) -> None:
    assert _asks(tmp_path, list(HERMES)) == []


def test_ordinary_text_put_together_as_it_runs_does_not_ask(tmp_path: Path) -> None:
    assert _asks(tmp_path, list(GENERAL)) == []


def test_the_listed_ordinary_commands_still_ask(tmp_path: Path) -> None:
    # One that goes quiet belongs in the lists above.
    assert _asks(tmp_path, list(KNOWN_ASKS)) == list(KNOWN_ASKS)


@pytest.mark.parametrize("after", [1, 2])
def test_ordinary_hermes_commands_over_windows_lines_do_not_ask(
    tmp_path: Path, after: int
) -> None:
    # A break inside quotes, in a search, or between ``-p`` and its value is left
    # out: a shell that keeps the carriage return runs the next line alone.
    commands = [
        _continued(command, after)
        for command in HERMES
        if command.startswith(("hermes ", "petasos ", "pip "))
        and not command.startswith(("hermes -p", "hermes --profile"))
        and not {"'", '"'} & set(command)
        and command.count(" ") > after
    ]
    assert len(commands) > 100
    assert _asks(tmp_path, commands) == []
