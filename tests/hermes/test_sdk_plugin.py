"""The parts of the SDK plugin that need no Hermes."""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.commands import install_registered_cli
from petasos.hermes.sdk import SdkHost, commands
from scripts.write_sdk_plugin import TARGET, files, present

if TYPE_CHECKING:
    from pathlib import Path


def test_the_two_plugin_directories_agree() -> None:
    fix = "Run: python -m scripts.write_sdk_plugin, then commit hermes-plugin/petasos-sdk"
    expected, committed = files(), present(TARGET)
    assert committed.keys() == expected.keys(), fix
    for name, content in expected.items():
        assert committed[name].replace(b"\r\n", b"\n") == content.replace(b"\r\n", b"\n"), fix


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


@pytest.mark.parametrize("sdk", [True, False])
def test_doctor_accepts_the_manifest_for_the_installed_entry(tmp_path: Path, sdk: bool) -> None:
    from petasos.hermes.doctor_install import manifest_check
    from petasos.hermes.manifest import ENTRY_PATH, render_manifest

    plugin = tmp_path / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    entry = TARGET / "__init__.py" if sdk else ENTRY_PATH
    (plugin / "__init__.py").write_bytes(entry.read_bytes())
    (plugin / "plugin.yaml").write_text(render_manifest(sdk=sdk), encoding="utf-8")
    assert manifest_check(plugin, tmp_path).status == "ok"


def test_a_repair_keeps_the_sdk_entry(tmp_path: Path) -> None:
    from petasos.hermes.doctor_install import manifest_check
    from petasos.hermes.manifest import render_manifest

    plugin = tmp_path / "plugins" / "petasos"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_bytes((TARGET / "__init__.py").read_bytes())
    manifest = render_manifest(sdk=True).replace("description:", "# edited\ndescription:", 1)
    (plugin / "plugin.yaml").write_text(manifest, encoding="utf-8")
    check = manifest_check(plugin, tmp_path)
    assert check.status == "warn"
    assert "#hermes-plugin/petasos-sdk --enable --yes-deps --force" in check.next_step


@pytest.mark.parametrize("native_first", [True, False])
def test_sdk_approval_order_includes_legacy_plugins(
    monkeypatch: pytest.MonkeyPatch, native_first: bool
) -> None:
    from types import SimpleNamespace

    from petasos.hermes.host import sdk_question_hidden_by

    class Callback:
        def __init__(self, phase: str) -> None:
            self.hook = SimpleNamespace(phase=phase)

    ours = Callback("decide")

    def other() -> None:
        pass

    observer = Callback("observe")
    callbacks = [other, ours] if native_first else [ours, other]
    manager = SimpleNamespace(
        _hooks={"pre_tool_call": [observer, *callbacks]},
        _hook_owners={
            ("pre_tool_call", id(ours)): "petasos",
            ("pre_tool_call", id(other)): "z-asks",
        },
    )
    modules = {
        "hermes_cli.plugins": SimpleNamespace(get_plugin_manager=lambda: manager),
        "hermes_cli.plugin_sdk.delivery": SimpleNamespace(SdkCallback=Callback),
    }
    monkeypatch.setattr("petasos.hermes.host.load_module", modules.get)
    assert sdk_question_hidden_by() == "the plugin 'z-asks'"
    manager._hooks["pre_tool_call"] = [observer, ours]
    assert sdk_question_hidden_by() == ""
    manager._hook_owners.clear()
    assert sdk_question_hidden_by() == "another plugin"
