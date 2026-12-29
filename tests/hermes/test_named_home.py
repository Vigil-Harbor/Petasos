"""Every command that writes names the home first, and a preview writes nothing."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING, Any

import pytest

from petasos.cli import main
from petasos.hermes.manifest import render_plugin_project
from tests.hermes.conftest import enabled_config, healthy_home, write_config

if TYPE_CHECKING:
    from pathlib import Path

_OLD = "petasos:\n  fail_mode: open\n"


def _snapshot(home: Path) -> dict[str, bytes]:
    return {str(path): path.read_bytes() for path in home.rglob("*") if path.is_file()}


@pytest.fixture
def chosen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home no flag names. The environment names it, as it does for a person."""
    home = healthy_home(tmp_path / "chosen", monkeypatch)
    write_config(home, enabled_config() + _OLD)
    monkeypatch.setenv("HERMES_HOME", str(home))
    return home


@pytest.mark.parametrize(
    ("argv", "writer"),
    [
        (["hermes", "install"], "petasos.hermes.install.place_wheel"),
        (["hermes", "install", "--released", "--run"], "petasos.hermes.install.use_home"),
        (["hermes", "refresh"], "petasos.hermes.commands.refresh_plugin"),
        (["config", "set", "level", "strict"], "petasos.hermes.config_set.write_settings"),
        (["config", "migrate", "--write"], "petasos.hermes.migrate_cmd.write_settings"),
        (["scanner", "add", "presidio"], "petasos.hermes.scanners_cmd.set_extra"),
        (["scanner", "remove", "presidio"], "petasos.hermes.scanners_cmd.set_extra"),
        (["hermes", "pin", "--write"], "petasos.hermes.commands.change_pin"),
        (["hermes", "unpin", "--write"], "petasos.hermes.commands.change_pin"),
    ],
    ids=lambda value: "-".join(value) if isinstance(value, list) else "",
)
def test_a_command_that_writes_has_already_named_the_home(
    chosen: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    writer: str,
) -> None:
    printed: list[str] = []

    class _Written(BaseException):
        pass

    def write(*_args: Any, **_kwargs: Any) -> None:
        printed.append(capsys.readouterr().out)
        raise _Written

    monkeypatch.setattr(writer, write)
    with pytest.raises(_Written):
        main(argv)
    assert str(chosen) in printed[0]
    assert "HERMES_HOME environment variable" in printed[0]


@pytest.mark.parametrize(
    "argv",
    [
        ["hermes", "install", "--dry-run"],
        ["hermes", "install", "--released"],
        ["hermes", "install", "--released", "--run", "--dry-run"],
        ["config", "migrate"],
        ["hermes", "pin"],
        ["doctor"],
    ],
    ids="-".join,
)
def test_a_preview_leaves_the_home_alone(
    chosen: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    (chosen / "plugins" / "petasos" / "pyproject.toml").write_text(render_plugin_project())
    before = _snapshot(chosen)
    main(argv)
    assert str(chosen) in capsys.readouterr().out
    assert _snapshot(chosen) == before


@pytest.mark.parametrize("errors", ["strict", "surrogateescape"])
def test_a_home_the_output_cannot_spell_does_not_end_the_command(
    tmp_path: Path, errors: str
) -> None:
    """Windows gives piped output a code page that lacks most letters."""
    done = subprocess.run(
        [sys.executable, "-m", "petasos", "doctor", "--home", str(tmp_path / "\u0141ukasz")],
        env={**os.environ, "PYTHONIOENCODING": f"cp1252:{errors}", "PYTHONUTF8": "0"},
        capture_output=True,
        check=False,
        timeout=120,
    )

    assert b"UnicodeEncodeError" not in done.stdout + done.stderr
    assert b"\\u0141ukasz" in done.stdout
