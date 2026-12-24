"""The plugin directory's own file, when the installed package cannot serve it."""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from petasos.hermes.invocation import RELEASED_COMMAND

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
    assert f"Run {RELEASED_COMMAND} --force and restart" in decision["message"]
    assert "may not be out yet" in decision["message"]
    assert "hermes plugins disable petasos" in decision["message"]
    setup, run = ctx.commands["petasos"]
    parser = argparse.ArgumentParser()
    setup(parser)
    assert run(parser.parse_args(["doctor", "--json"])) == 2
    printed = capsys.readouterr().out
    assert f"Run {RELEASED_COMMAND} --force and restart" in printed
    if version is not None:
        assert version in printed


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
    assert "could not start: the host has no register_hook2" in message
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
    assert "hermes petasos unpin removes the pin" in message
    before, _, after = message.partition(f"plugins.enabled in {tmp_path / 'config.yaml'}")
    assert "plugins disable" not in before
    assert "run hermes plugins disable petasos and restart Hermes" in after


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
