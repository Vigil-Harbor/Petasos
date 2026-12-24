"""Doctor says which profile it checked, and which others nobody checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.hermes.doctor import examine, render_text
from petasos.hermes.install import render_project
from petasos.hermes.invocation import RELEASED_COMMAND
from petasos.hermes.manifest import render_plugin_project
from tests.hermes.conftest import enabled_config, healthy_home, write_config, write_plugin

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _text(home: Path) -> str:
    return render_text(examine(home, home_reason="test"), verbose=False, color=False)


def test_an_unguarded_profile_is_named_with_the_command_that_guards_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("petasos.hermes.dashboard.manifest.tab_source", lambda: None)
    home = healthy_home(tmp_path, monkeypatch)
    project = home / "plugins" / "petasos" / "pyproject.toml"
    project.write_text(render_plugin_project(), encoding="utf-8")
    before = examine(home, home_reason="test")
    coder = home / "profiles" / "coder"
    coder.mkdir(parents=True)
    (coder / "SOUL.md").touch()
    report = examine(home, home_reason="test")
    text = _text(home)
    assert "Profile: default" in text
    assert "not turned on in profile coder" in text
    line = next(row for row in text.splitlines() if RELEASED_COMMAND in row)
    assert str(coder) in line
    # The verdict is about the profile that was checked.
    assert report.verdict == before.verdict

    # A home whose Petasos came from a checkout gets the checkout's command.
    project.write_text(render_project("wheels/x/petasos.whl"), encoding="utf-8")
    assert "hermes install --home" in _text(home)


def test_a_guarded_profile_is_not_reported_and_a_paused_one_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    coder = home / "profiles" / "coder"
    write_plugin(coder)
    write_config(coder, enabled_config())
    assert "Other profiles" not in _text(home)
    checked = _text(coder)
    assert "Profile: coder" in checked and "Other profiles" not in checked

    write_config(home, enabled_config().replace("enabled: true", "enabled: false"))
    assert "not turned on in profile default" in _text(coder)
