"""The plugin directory's own file, when the installed package cannot serve it."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import runpy
import shutil
import sys
import types
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest

from petasos.hermes.install import render_project
from petasos.hermes.invocation import RELEASED_COMMAND

_FIX = RELEASED_COMMAND.replace("hermes ", "hermes -p default ", 1) + " --force"
_ENTRY = Path(__file__).resolve().parents[2] / "hermes-plugin" / "petasos" / "__init__.py"


class _Ctx:
    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.hooks: dict[str, Any] = {}
        self.commands: dict[str, tuple[Any, Any]] = {}

    def get_config(self, key: str, default: object = None) -> object:
        return self.enabled if key == "enabled" else default

    def register_hook(self, name: str, handler: object) -> None:
        self.hooks[name] = handler

    def register_cli_command(self, name: str, _help: str, setup: object, run: object) -> None:
        self.commands[name] = (setup, run)


def _load(home: Path) -> Any:
    """Import a copy of the entry file from ``home``'s plugin directory, as Hermes does."""
    target = home / "plugins" / "petasos" / "__init__.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(_ENTRY, target)
    spec = importlib.util.spec_from_file_location("petasos_entry_under_test", target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _package(monkeypatch: pytest.MonkeyPatch, *, version: str | None) -> None:
    """Put a petasos without the Hermes adapter in place of the real one."""
    for name in [n for n in sys.modules if n == "petasos" or n.startswith("petasos.")]:
        monkeypatch.delitem(sys.modules, name)

    def installed(name: str) -> str:
        assert name == "petasos"
        if version is None:
            raise metadata.PackageNotFoundError(name)
        return version

    monkeypatch.setattr(metadata, "version", installed)
    if version is None:
        monkeypatch.setitem(sys.modules, "petasos", None)
        return
    old = types.ModuleType("petasos")
    old.__path__ = []
    old.__version__ = version  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "petasos", old)


@pytest.mark.parametrize("version", ["0.5.0", None])
def test_a_package_that_cannot_serve_the_plugin_blocks_and_names_the_fix(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    version: str | None,
) -> None:
    entry = _load(tmp_path)
    _package(monkeypatch, version=version)
    ctx = _Ctx()
    entry.register(ctx)
    decision = ctx.hooks["pre_tool_call"](tool_name="read_file", args={"path": "a"}, task_id="t")
    assert decision["action"] == "block"
    assert f"Run {_FIX} and restart" in decision["message"]
    assert "may not be out yet" in decision["message"]
    assert "hermes -p default plugins disable petasos" in decision["message"]
    assert str(tmp_path) in decision["message"]
    setup, run = ctx.commands["petasos"]
    parser = argparse.ArgumentParser()
    setup(parser)
    assert run(parser.parse_args(["doctor"])) == 2
    printed = capsys.readouterr().out
    assert printed.strip() == decision["message"]
    if version is not None:
        assert version in printed
    # A program that asks for JSON gets doctor's fields.
    assert run(parser.parse_args(["doctor", "--json"])) == 2
    report = json.loads(capsys.readouterr().out)
    assert (report["verdict"], report["exit_code"]) == ("not_protected", 2)
    assert report["home"] == str(tmp_path)
    assert report["checks"][0]["next_step"] == _FIX


_BROKEN = {
    "a syntax error": {"__init__.py": "def ("},
    "an error at import": {"__init__.py": "raise RuntimeError('half written')"},
    "an exit at import": {"__init__.py": "raise SystemExit(3)"},
    "an error while binding": {
        "__init__.py": "",
        "hermes/__init__.py": "",
        "hermes/plugin.py": "def register(ctx):\n    ctx.register_hook2()\n",
    },
    "another version's adapter": {
        "__init__.py": "",
        "hermes/__init__.py": "",
        "hermes/plugin.py": "def attach(ctx): ...\n",
    },
}


@pytest.mark.parametrize("files", _BROKEN.values(), ids=_BROKEN.keys())
def test_no_broken_package_leaves_hermes_without_the_hook_and_the_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: dict[str, str]
) -> None:
    """Hermes logs a plugin that raises and runs the agent unchecked."""
    entry = _load(tmp_path / "home")
    for name in [n for n in sys.modules if n == "petasos" or n.startswith("petasos.")]:
        monkeypatch.delitem(sys.modules, name)
    for name, text in files.items():
        path = tmp_path / "site" / "petasos" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "site"))
    before = set(sys.modules)
    ctx = _Ctx()
    try:
        entry.register(ctx)
    finally:
        for name in set(sys.modules) - before:
            del sys.modules[name]
    decision = ctx.hooks["pre_tool_call"](tool_name="read_file", args={}, task_id="t")
    assert decision["action"] == "block"
    assert "cannot check anything" in decision["message"]
    assert "petasos" in ctx.commands


def test_a_message_that_cannot_be_built_still_blocks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _load(tmp_path)
    _package(monkeypatch, version=None)
    monkeypatch.setattr(entry, "_describe", lambda exc: 1 / 0)
    ctx = _Ctx()
    entry.register(ctx)
    assert "blocks every tool call" in ctx.hooks["pre_tool_call"]()["message"]
    assert "petasos" in ctx.commands


def test_a_checkouts_plugin_is_sent_back_to_the_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The README's command would replace the build the person is working on."""
    entry = _load(tmp_path)
    project = tmp_path / "plugins" / "petasos" / "pyproject.toml"
    project.write_text(render_project("x/petasos.whl"), encoding="utf-8")
    _package(monkeypatch, version=None)
    ctx = _Ctx()
    entry.register(ctx)
    message = ctx.hooks["pre_tool_call"]()["message"]
    assert "Run petasos hermes install --home " in message and str(tmp_path) in message
    assert "plugins install" not in message


def test_the_fix_names_the_profile_the_plugin_belongs_to(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _load(tmp_path / "profiles" / "ops")
    _package(monkeypatch, version="0.5.0")
    ctx = _Ctx()
    entry.register(ctx)
    message = ctx.hooks["pre_tool_call"]()["message"]
    assert "Run hermes -p ops plugins install " in message


def test_a_paused_petasos_that_cannot_load_does_not_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _load(tmp_path)
    _package(monkeypatch, version="0.5.0")
    ctx = _Ctx(enabled=False)
    entry.register(ctx)
    assert "pre_tool_call" not in ctx.hooks
    assert "petasos" in ctx.commands


def test_a_package_that_fails_while_it_starts_blocks_and_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A newer Hermes, or a damaged file, can fail after the import succeeded."""
    entry = _load(tmp_path)

    def broken(_ctx: object) -> None:
        raise AttributeError("the host has no register_hook2")

    monkeypatch.setattr("petasos.hermes.plugin.register", broken)
    ctx = _Ctx()
    entry.register(ctx)
    message = ctx.hooks["pre_tool_call"]()["message"]
    assert "could not start: AttributeError: the host has no register_hook2" in message
    assert "too old" not in message
    assert "petasos" in ctx.commands


def test_a_pinned_plugin_says_where_the_pin_is(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Turning a pinned plugin off takes its package away and leaves the pin."""
    entry = _load(tmp_path)
    _package(monkeypatch, version=None)
    scope = types.ModuleType("hermes_cli.managed_scope")
    scope.load_managed_config = lambda: {"plugins": {"enabled": ["petasos"]}}  # type: ignore[attr-defined]
    scope.get_managed_dir = lambda: tmp_path  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_cli", types.ModuleType("hermes_cli"))
    monkeypatch.setitem(sys.modules, "hermes_cli.managed_scope", scope)
    ctx = _Ctx()
    entry.register(ctx)
    message = ctx.hooks["pre_tool_call"]()["message"]
    before, _, after = message.partition(f"plugins.enabled in {tmp_path / 'config.yaml'}")
    assert "plugins disable" not in before
    assert "run hermes -p default plugins disable petasos and restart Hermes" in after


def test_a_package_with_the_adapter_is_bound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _load(tmp_path)
    bound: list[object] = []
    monkeypatch.setattr("petasos.hermes.plugin.register", bound.append)
    ctx = _Ctx()
    entry.register(ctx)
    assert bound == [ctx]
    assert ctx.hooks == {}


def _hermes_cli(monkeypatch: pytest.MonkeyPatch, *, typed: str | None) -> None:
    """Hermes running a command with ``-p typed``."""
    main = types.ModuleType("hermes_cli.main")
    main.explicit_cli_profile = lambda: typed  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_cli", types.ModuleType("hermes_cli"))
    monkeypatch.setitem(sys.modules, "hermes_cli.main", main)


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
def test_the_plugin_from_0_5_is_told_how_to_replace_itself(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    folder: str,
    typed: str | None,
    names: str,
) -> None:
    """Its first import still fails, now with a sentence Hermes logs and a person sees."""
    _hermes_cli(monkeypatch, typed=typed)
    # Hermes also checks a plugin with this set to a scratch folder.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-validate-x"))
    entry = tmp_path / folder / "plugins" / "petasos" / "__init__.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("from petasos._types import Severity\n", encoding="utf-8")
    with pytest.raises(ModuleNotFoundError, match="nothing is checking tool calls") as caught:
        runpy.run_path(str(entry))
    # The command is for the profile whose plugin failed.
    fix = RELEASED_COMMAND.replace("hermes", names, 1)
    assert f"Run {fix} --force and restart Hermes" in str(caught.value)
    assert str(caught.value) in capsys.readouterr().err


def test_a_copy_hermes_checks_names_the_profile_that_was_typed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _load(tmp_path / "hermes-plugin-doctor-x")
    _package(monkeypatch, version="0.5.0")
    _hermes_cli(monkeypatch, typed="coder")
    ctx = _Ctx()
    entry.register(ctx)
    message = ctx.hooks["pre_tool_call"]()["message"]
    assert "Run hermes -p coder plugins install" in message
    assert "hermes-plugin-doctor" not in message and "default" not in message
