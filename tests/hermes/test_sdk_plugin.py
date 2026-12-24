"""The parts of the SDK plugin that need no Hermes."""

from __future__ import annotations

import argparse
import runpy
import shutil
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from petasos.hermes.commands import install_registered_cli
from petasos.hermes.sdk import SdkHost, commands
from scripts.write_sdk_plugin import TARGET, files

if TYPE_CHECKING:
    from pathlib import Path


def test_the_two_plugin_directories_agree() -> None:
    fix = "Run: python -m scripts.write_sdk_plugin"
    for name, content in files().items():
        committed = (TARGET / name).read_text(encoding="utf-8")
        assert committed == content.decode().replace("\r\n", "\n"), fix


@pytest.mark.parametrize(
    ("folder", "typed", "names"),
    [
        ("profiles/coder", None, "hermes -p coder"),
        ("root", None, "hermes -p default"),
        # Hermes's plugin doctor checks a copy in a temporary home.
        ("hermes-plugin-doctor-x", "coder", "hermes -p coder"),
        ("hermes-plugin-doctor-x", None, "hermes"),
    ],
)
def test_the_repair_names_the_profile_that_was_asked_about(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str, typed: str | None, names: str
) -> None:
    main = MagicMock()
    main.explicit_cli_profile.return_value = typed
    for name in ("hermes_sdk", "hermes_sdk.hooks", "hermes_cli"):
        monkeypatch.setitem(sys.modules, name, MagicMock())
    monkeypatch.setitem(sys.modules, "hermes_cli.main", main)
    monkeypatch.setitem(sys.modules, "petasos.hermes.sdk", None)
    entry = tmp_path / folder / "plugins" / "petasos" / "__init__.py"
    entry.parent.mkdir(parents=True)
    shutil.copy(TARGET / "__init__.py", entry)
    problem = runpy.run_path(str(entry))["_state"]["problem"]
    assert f"Run {names} plugins install https" in problem
    assert f"run {names} plugins disable petasos" in problem
    assert "hermes-plugin-doctor" not in problem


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
