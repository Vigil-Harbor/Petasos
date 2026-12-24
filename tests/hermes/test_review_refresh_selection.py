"""Refresh eligibility and repair advice use Hermes's effective plugin lists."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from petasos.hermes import install
from petasos.hermes.doctor import examine
from petasos.hermes.doctor_support import enable_command
from petasos.hermes.invocation import command
from petasos.hermes.pin_cmd import change_pin
from tests.hermes.conftest import write_config
from tests.hermes.test_install import _install, _probe
from tests.hermes.test_pin import scope as scope
from tests.hermes.test_refresh import _run, _saved, _snapshot
from tests.hermes.test_review_install_support import isolated_home as isolated_home

if TYPE_CHECKING:
    from pathlib import Path
    from types import SimpleNamespace


@pytest.mark.parametrize("pinned", [False, True])
def test_refresh_admits_effectively_enabled_plugin(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, pinned: bool
) -> None:
    wheel = _saved(scope.home, monkeypatch)
    old = wheel.parent.parent / "old" / wheel.name
    if pinned:
        assert change_pin(scope.home, write=True)[1] == 0
        write_config(scope.home, "plugins: {}\n")
    before = (scope.home / "config.yaml").read_bytes()
    admitted = False

    def rebuild(*, repair: bool = False) -> tuple[bool, str]:
        nonlocal admitted
        admitted = True
        return True, "Hermes admitted the development wheel."

    monkeypatch.setattr(install, "republish", rebuild)
    monkeypatch.setattr(install, "probe_petasos", lambda _: _probe(wheel if admitted else old))
    result = _run(scope.home)
    assert result.exit_code == 0
    assert admitted
    assert not old.exists()
    assert wheel.exists()
    assert (scope.home / "config.yaml").read_bytes() == before
    assert "not turned on" not in result.text


@pytest.mark.parametrize("blocked_list", ["enabled", "disabled"])
def test_refresh_refusal_names_a_working_pin_repair(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, blocked_list: str
) -> None:
    wheel = _saved(scope.home, monkeypatch)
    assert change_pin(scope.home, write=True)[1] == 0
    document = scope.read()
    document["plugins"][blocked_list] = [] if blocked_list == "enabled" else ["petasos"]
    (scope.directory / "config.yaml").write_text(json.dumps(document), encoding="utf-8")
    before = _snapshot(scope.home)
    result = _run(scope.home)
    assert result.exit_code == 2
    assert _snapshot(scope.home) == before
    assert enable_command(scope.home) not in result.text
    assert command("hermes unpin", registered=False, home=scope.home) in result.text
    assert result.report is None
    report = examine(scope.home, home_reason="test")
    enabled = next(check for check in report.checks if check.id == "plugin_enabled")
    assert command("hermes unpin", registered=False, home=scope.home) in enabled.next_step
    # Follow the repair with explicit acceptance of the profile values it prints.
    text, code = change_pin(scope.home, remove=True, write=True, accept_profile_changes=True)
    assert code == 0, text
    monkeypatch.setattr(install, "probe_petasos", lambda _: _probe(wheel))
    assert _run(scope.home).exit_code == 0


def test_unpinned_refresh_refusal_still_names_enable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved(tmp_path, monkeypatch)
    write_config(tmp_path, "plugins: {}\n")
    result = _run(tmp_path)
    assert result.exit_code == 2
    assert enable_command(tmp_path) in result.text


def test_install_fallback_recognises_effective_enablement(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = _saved(scope.home, monkeypatch)
    assert change_pin(scope.home, write=True)[1] == 0
    write_config(scope.home, "plugins: {}\n")
    monkeypatch.setattr("petasos.hermes.wheel._wheel_bytes", lambda: (wheel.read_bytes(), ""))
    monkeypatch.setattr(install, "enable_plugin", lambda: (False, "Hermes did not enable it."))
    monkeypatch.setattr(install, "probe_petasos", lambda _: _probe(wheel))
    result = _install(scope.home)
    assert "tool calls are not checked yet" not in result.text
    assert "already turned on" in result.text


def test_handwritten_managed_selection_does_not_offer_noop_unpin(
    scope: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved(scope.home, monkeypatch)
    (scope.directory / "config.yaml").write_text(
        json.dumps({"plugins": {"enabled": [], "disabled": ["petasos"]}}),
        encoding="utf-8",
    )
    result = _run(scope.home)
    assert result.exit_code == 2
    assert "administrator" in result.text
    assert command("doctor", home=scope.home) in result.text
    assert enable_command(scope.home) not in result.text
    assert "hermes unpin" not in result.text


def test_unreadable_managed_selection_refuses_without_changing_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved(tmp_path, monkeypatch)
    before = _snapshot(tmp_path)

    def broken(document: object) -> object:
        raise RuntimeError("managed reader failed")

    monkeypatch.setattr("petasos.hermes.host.managed_overlay", broken)
    result = _run(tmp_path)
    assert result.exit_code == 2
    assert "could not be read" in result.text
    assert enable_command(tmp_path) not in result.text
    assert _snapshot(tmp_path) == before
