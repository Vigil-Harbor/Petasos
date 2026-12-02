"""Unusable files and absent settings on temporary profiles."""

from __future__ import annotations

from typing import TYPE_CHECKING

from petasos.cli import main
from petasos.hermes.settings import profile_binding, read_profile_env
from tests.hermes.conftest import write_plugin

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_undecodable_profile_is_broken(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(b"# invalid UTF-8: \xe9\n")
    assert profile_binding(path) == ("broken", None)


def test_config_set_reports_undecodable_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_plugin(tmp_path)
    path = tmp_path / "config.yaml"
    content = b"plugins:\n  enabled: [petasos]\n# \xe9\n"
    path.write_bytes(content)
    assert main(["config", "set", "level", "strict", "--home", str(tmp_path)]) == 2
    output = capsys.readouterr()
    assert "settings file could not be read" in output.out
    assert "Traceback" not in output.out + output.err
    assert path.read_bytes() == content


def test_undecodable_profile_env_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / ".env").write_bytes(b"PETASOS_HASH_KEY=\xe9\n")
    assert read_profile_env(tmp_path, "PETASOS_HASH_KEY") is None
