"""The parts of the SDK plugin that need no Hermes."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.commands import install_registered_cli
from petasos.hermes.sdk import SdkHost, commands
from scripts.write_sdk_plugin import SOURCE, TARGET, files, present

if TYPE_CHECKING:
    from pathlib import Path


def test_the_two_plugin_directories_agree() -> None:
    fix = "Run: python -m scripts.write_sdk_plugin, then commit hermes-plugin/petasos-sdk"
    expected, committed = files(), present(TARGET)
    assert committed.keys() == expected.keys(), fix
    for name, content in expected.items():
        assert committed[name].replace(b"\r\n", b"\n") == content.replace(b"\r\n", b"\n"), fix


def test_only_the_entry_itself_is_left_out_of_the_copy(tmp_path: Path) -> None:
    (tmp_path / "dashboard").mkdir()
    for name in ("__init__.py", "dashboard/__init__.py"):
        (tmp_path / name).touch()
    assert present(tmp_path).keys() == {"dashboard/__init__.py"}


def test_only_the_sdk_readme_says_whose_question_is_shown() -> None:
    limit = b"Petasos's own question is not shown"
    assert limit in files()["README.md"]
    assert limit not in present(SOURCE)["README.md"]


def test_the_fallback_doctor_takes_the_real_ones_options() -> None:
    entry = (TARGET / "__init__.py").read_text(encoding="utf-8")
    (doctor,) = (command for command in commands() if command.name == "petasos doctor")
    declared = re.findall(r'CliArgument\("(--\w+)"', entry)
    assert declared == [argument["name"] for argument in doctor.arguments]


@dataclass
class _Event:
    present: frozenset[str]
    empty_ids: frozenset[str]
    tool_name: str = "terminal"
    task_id: str | None = None
    turn_id: str | None = None


class _Settings:
    def get(self, key: str, default: object = None) -> object:
        return {"role": "coding"}.get(key, default)


def test_a_handler_gets_what_hermes_supplied(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An omitted field stays omitted, and an empty id arrives as the empty string it was."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    host = SdkHost(_Settings())
    seen: list[dict[str, object]] = []
    host.register_hook("pre_tool_call", lambda **fields: seen.append(fields))
    host.deliver(
        "pre_tool_call", _Event(frozenset({"tool_name", "task_id"}), frozenset({"task_id"}))
    )
    assert seen == [{"tool_name": "terminal", "task_id": ""}]
    assert host.get_config("role") == "coding"
    assert host.get_config("level", "unset") == "unset"
    assert host.home_path == tmp_path


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("doctor", "doctor --json"),
        ("unpin", "unpin --home h --accept-profile-changes"),
        ("config set", "config set role coding"),
        ("config migrate", "config migrate --write"),
        ("scanner add", "scanner add presidio"),
        ("scanner prepare", "scanner prepare presidio --json"),
        ("scanner", "scanner"),
        ("", ""),
    ],
)
def test_an_sdk_command_runs_what_the_parser_would(
    monkeypatch: pytest.MonkeyPatch, name: str, words: str
) -> None:
    """Hermes parses the declared arguments, and the command gets the same namespace."""
    ran: list[argparse.Namespace] = []

    def record(args: argparse.Namespace) -> int:
        ran.append(args)
        return 2

    monkeypatch.setattr("petasos.hermes.sdk.run_registered", record)
    parser = argparse.ArgumentParser()
    install_registered_cli(parser)
    expected = vars(parser.parse_args(words.split()))
    command = {command.name: command for command in commands()}[f"petasos {name}".strip()]
    fields = [str(each["name"]).lstrip("-").replace("-", "_") for each in command.arguments]
    assert command.run({field: expected[field] for field in fields}) == 2
    assert dict.fromkeys(expected) | vars(ran[0]) == expected
