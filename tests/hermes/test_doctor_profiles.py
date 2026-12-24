"""Doctor says which profile it checked, and which others nobody checks."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from petasos.cli import main
from petasos.hermes.doctor import examine, render_text
from petasos.hermes.doctor_support import enable_command
from petasos.hermes.install import render_project
from petasos.hermes.invocation import RELEASED_COMMAND
from petasos.hermes.manifest import render_plugin_project
from tests.hermes.conftest import (
    enabled_config,
    healthy_home,
    link_directory,
    write_config,
    write_plugin,
)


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


def test_commands_reach_the_profile_that_was_checked_when_hermes_starts_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    for name in ("alpha", "coder"):
        (home / "profiles" / name).mkdir(parents=True)
        (home / "profiles" / name / "SOUL.md").touch()
    assert "Hermes starts" not in _text(home)
    assert "-p default" not in enable_command(home)

    (home / "active_profile").write_text("coder", encoding="utf-8")
    text = _text(home)
    # The profile Hermes starts is the one to guard first.
    assert "Hermes starts coder unless you name another profile." in text
    assert next(row for row in text.splitlines() if row.startswith("Next: ")).count("coder") == 1
    # Given only the root, Hermes would run the command for coder.
    assert "hermes -p default plugins enable petasos" in enable_command(home)
    assert "-p default" not in enable_command(home / "profiles" / "coder")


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


def _plain(home: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    """``petasos doctor`` as the upgrade guide has a person run it."""
    capsys.readouterr()
    code = main(["doctor", "--home", str(home)])
    return code, capsys.readouterr().out


@pytest.mark.parametrize("protected", [True, False])
def test_plain_doctor_is_no_all_clear_while_another_profile_goes_unchecked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected: bool,
) -> None:
    """Upgrading one profile gives all of them the new package, which the old entry cannot use."""
    monkeypatch.setattr("petasos.hermes.dashboard.manifest.tab_source", lambda: None)
    home = healthy_home(tmp_path / "separate", monkeypatch)
    project = home / "plugins" / "petasos" / "pyproject.toml"
    project.write_text(render_plugin_project(), encoding="utf-8")
    if not protected:
        write_config(home, enabled_config().replace("enabled: true", "enabled: false"))
    work = home / "profiles" / "work"
    entry = write_plugin(work) / "__init__.py"
    write_config(work, enabled_config())
    (work / "plugins" / "petasos" / "pyproject.toml").write_text(render_plugin_project(), "utf-8")
    before, text = _plain(home, capsys)
    assert "Profile work" not in text

    entry.write_text("from petasos._types import Severity\n", encoding="utf-8")
    code, text = _plain(home, capsys)
    lines = text.splitlines()
    told = next(
        row for row in lines if "Profile work still has the plugin from Petasos 0.5" in row
    )
    assert "nothing checks tool calls there" in told
    step = next(row for row in lines[lines.index(told) :] if "Next: " in row)
    assert str(work) in step and RELEASED_COMMAND in step and "--force" in step
    # 1 is "something needs a look", and a home that is not protected stays at 2.
    assert (before, code) == ((0, 1) if protected else (2, 2))
    assert not text.startswith("Protected. ")

    # Someone who turned the old plugin off there chose that, so it is only mentioned.
    write_config(work, "plugins:\n  enabled: []\n")
    code, text = _plain(home, capsys)
    assert code == before and "Petasos is not turned on in profile work" in text


@pytest.mark.parametrize("protected", [True, False])
def test_plain_doctor_names_a_linked_profile_without_calling_it_a_fault(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    protected: bool,
) -> None:
    home = healthy_home(tmp_path / "separate", monkeypatch)
    if not protected:
        write_config(home, enabled_config().replace("enabled: true", "enabled: false"))
    before, text = _plain(home, capsys)
    first = text.splitlines()[0]
    own = tmp_path / "own" / "profiles" / "side"
    write_plugin(own)
    write_config(own, enabled_config())
    link_directory(home / "profiles" / "side", own)
    code, text = _plain(home, capsys)
    lines = text.splitlines()
    assert (code, lines[0]) == (before, first) and before == (0 if protected else 2)
    told = next(row for row in lines if row.startswith("Profile side is a link"))
    assert "it was not checked" in told
    step = lines[lines.index(told) + 1]
    assert step.startswith("Next: petasos doctor --home ")
    code, text = _plain(Path(step.rpartition("--home ")[2].strip("'\"")), capsys)
    assert "Profile: side" in text and code == 0


def test_plain_doctor_warns_when_the_administrator_s_settings_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = healthy_home(tmp_path, monkeypatch)

    def damaged() -> None:
        raise ValueError("The managed file is damaged or unreadable.")

    monkeypatch.setattr("petasos.hermes.doctor_pin.read_managed", damaged)
    monkeypatch.setattr("petasos.hermes.doctor_pin.load_module", lambda _name: object())
    code, text = _plain(home, capsys)
    assert code == 1 and text.startswith("Protected, with warnings.")
    assert "The managed file is damaged or unreadable." in text


def test_a_linked_profile_is_named_and_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    own = tmp_path / "own" / "profiles" / "work"
    write_plugin(own)
    write_config(own, enabled_config())
    home = healthy_home(tmp_path / "separate", monkeypatch)
    link_directory(home / "profiles" / "work", own)
    monkeypatch.setenv("HERMES_HOME", str(home))
    opened: list[str] = []

    def watch(event: str, args: tuple[object, ...]) -> None:
        if event == "open" and watching:
            opened.append(str(args[0]))

    # An audit hook cannot be removed, so it only records during this run.
    watching = True
    sys.addaudithook(watch)
    main(["doctor"])
    watching = False
    link = str(home / "profiles" / "work")
    assert opened and not [path for path in opened if path.startswith((str(own), link))]
    assert "Profile work is a link to a folder outside this Hermes home" in capsys.readouterr().out
