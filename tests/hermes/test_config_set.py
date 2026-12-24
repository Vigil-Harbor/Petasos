"""``petasos config set`` and ``hermes petasos config set`` refuse Required Semgrep."""

from __future__ import annotations

import argparse
import shlex
from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from petasos.hermes.commands import install_registered_cli, run_registered
from tests.hermes.conftest import write_config, write_plugin

if TYPE_CHECKING:
    from pathlib import Path


_REQUIRED = (
    '        overrides:\n          scanners:\n            semgrep:\n              enabled: "on"\n'
)


def _home(tmp_path: Path, overrides: str = "") -> None:
    write_plugin(tmp_path)
    (tmp_path / "config.yaml").write_text(
        "plugins:\n"
        "  enabled:\n"
        "    - petasos\n"
        "  entries:\n"
        "    petasos:\n"
        "      settings:\n"
        "        enabled: true\n"
        "        role: general\n"
        "        level: balanced\n"
        f"{overrides}",
        encoding="utf-8",
    )


def _remember(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def remember(values: dict[str, Any], *, plugin_dir: Path) -> None:
        calls.append({"values": dict(values), "plugin_dir": plugin_dir})

    monkeypatch.setattr("petasos.hermes.config_set.write_settings", remember)
    return calls


def test_set_required_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Setting Semgrep to Required does not call Hermes's writer."""
    _home(tmp_path)
    calls = _remember(monkeypatch)
    code = main(["config", "set", "scanners.semgrep.enabled", "on", "--home", str(tmp_path)])
    out = capsys.readouterr().out

    assert code == 2
    assert calls == []
    assert "can only be set to Never" in out
    assert "on" not in (tmp_path / "config.yaml").read_text(encoding="utf-8")


def test_set_something_else_while_required_is_stored_names_the_fix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Leaving Required in place while changing another setting is refused."""
    _home(tmp_path, _REQUIRED)
    before = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    calls = _remember(monkeypatch)
    code = main(["config", "set", "level", "strict", "--home", str(tmp_path)])
    out = capsys.readouterr().out

    assert code == 2
    assert calls == []
    assert "petasos config set scanners.semgrep.enabled off" in out
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == before


def test_set_off_is_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command the doctor prints does turn Required off."""
    _home(tmp_path, _REQUIRED)
    calls = _remember(monkeypatch)
    code = main(["config", "set", "scanners.semgrep.enabled", "off", "--home", str(tmp_path)])
    out = capsys.readouterr().out

    assert code == 0
    assert "\nSaved. An agent started from now on uses the saved value for " in out
    assert "until it restarts" in out
    assert calls[0]["values"]["overrides"]["scanners"]["semgrep"]["enabled"] == "off"
    assert calls[0]["plugin_dir"] == tmp_path / "plugins" / "petasos"


def test_registered_set_refuses_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``hermes petasos config set`` uses the same refusal."""
    _home(tmp_path)
    calls = _remember(monkeypatch)
    parser = argparse.ArgumentParser(prog="hermes")
    sub = parser.add_subparsers(dest="command")
    target = sub.add_parser("petasos")
    install_registered_cli(target)
    args = parser.parse_args(
        [
            "petasos",
            "config",
            "set",
            "scanners.semgrep.enabled",
            "on",
            "--home",
            str(tmp_path),
        ]
    )
    code = run_registered(args)
    out = capsys.readouterr().out

    assert code == 2
    assert calls == []
    assert "can only be set to Never" in out


@pytest.mark.parametrize(
    ("old", "value", "stored"),
    [
        ("scanner_timeout_seconds", "12", {"scanners": {"timeout_seconds": 12.0}}),
        ("profile_name", "code_generation", "coding"),
    ],
)
def test_a_setting_name_from_0_5_leads_to_a_command_that_stores_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    old: str,
    value: str,
    stored: object,
) -> None:
    _home(tmp_path)
    calls = _remember(monkeypatch)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert main(["config", "set", old, value]) == 2
    assert calls == []
    printed = capsys.readouterr().out.split("Next: ")[1].strip()
    assert main(shlex.split(printed, posix=False)[1:5]) == 0
    # Only that setting is sent, so one nobody chose does not look chosen.
    assert list(calls[0]["values"].values()) == [stored]


@pytest.mark.parametrize(
    ("old", "value", "says"),
    [
        # A value the renamed setting refuses gets no command to run.
        ("scanner_timeout_seconds", "soon", "scanners.timeout_seconds needs a number"),
        ("fold_leet", "true", "no setting named fold_leet"),
        ("disabled_scanners", "presidio", "scanners"),
        ("never_a_setting", "1", "no setting named never_a_setting"),
    ],
)
def test_a_name_with_nothing_to_run_says_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old: str, value: str, says: str
) -> None:
    _home(tmp_path)
    assert main(["config", "set", old, value, "--home", str(tmp_path)]) == 2
    said = capsys.readouterr().out
    assert says in said and "Next:" not in said


def test_an_old_value_that_does_not_fit_yet_gets_a_step_that_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """0.5 took 60 with a third tier of 70. The new third tier is 50 until that is carried over."""
    _home(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert main(["config", "set", "tier2_threshold", "60"]) == 2
    said = capsys.readouterr().out
    assert "Next:" not in said
    assert "tier3 50.0" in said and "Change the others first" in said

    write_config(tmp_path, "petasos:\n  tier2_threshold: 60\n  tier3_threshold: 70\n")
    assert main(["config", "set", "tier2_threshold", "60"]) == 2
    step = capsys.readouterr().out.split("Next: ")[1].strip()
    assert main([*shlex.split(step, posix=False)[1:3], "--write"]) == 2
    # Hermes is not here to store it, and nothing else is in the way.
    assert "Hermes did not store the settings" in capsys.readouterr().out
