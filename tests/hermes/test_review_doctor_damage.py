"""Doctor diagnoses damaged profile files without losing its failure status."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from petasos.hermes.commands import _doctor
from petasos.hermes.doctor import examine
from tests.hermes.conftest import enabled_config, healthy_home, write_config
from tests.hermes.test_environment import _facts

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("relative", "check_id"),
    [
        # No ``.env`` case: Petasos does not open it; Hermes decodes it (PET-326).
        ("config.yaml", "settings"),
        ("plugins/petasos/pyproject.toml", "plugin_files"),
        ("plugins/petasos/__init__.py", "plugin_files"),
        ("plugins/petasos/plugin.yaml", "plugin_manifest"),
        ("plugins/petasos/dashboard/manifest.json", "dashboard"),
        ("plugins/petasos/dashboard/plugin_api.py", "dashboard"),
        ("plugins/petasos/dashboard/index.js", "dashboard"),
    ],
)
def test_damaged_utf8_is_a_failed_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: str, check_id: str
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    (home / relative).write_bytes(b"\xff\xfe\x80")
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    check = next(c for c in report.checks if c.id == check_id)
    assert check.status == "fail"
    assert check.next_step
    assert any(c.id == "hermes" for c in report.checks)


@pytest.mark.parametrize("damage", [b"\xff", b"[project\n"])
def test_damaged_dependency_file_with_committed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: bytes
) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    _facts(home, '{"ok": true, "version": "0.5.0"}')
    (home / "plugins/petasos/pyproject.toml").write_bytes(damage)
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    check = next(c for c in report.checks if c.id == "hermes_environment")
    assert check.status == "fail"
    assert "dependency" in check.summary


def test_recursive_yaml_is_a_failed_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(
        home, enabled_config().replace("overrides: {}", "overrides: &self {tools: *self}")
    )
    report = examine(home, home_reason="test")
    assert report.exit_code == 2
    assert next(c for c in report.checks if c.id == "settings").status == "fail"


def test_shared_yaml_alias_is_readable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = healthy_home(tmp_path, monkeypatch)
    write_config(home, enabled_config(extra="one: &shared {value: example}\ntwo: *shared\n"))
    report = examine(home, home_reason="test")
    assert report.exit_code == 0


@pytest.mark.parametrize("stage", ["resolve_target", "examine", "render_text"])
def test_unexpected_doctor_error_is_one_line_and_exit_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stage: str
) -> None:
    home = healthy_home(tmp_path, monkeypatch)

    def broken(*args: object, **kwargs: object) -> object:
        raise RuntimeError("unexpected\nmultiline failure")

    monkeypatch.setattr(f"petasos.hermes.commands.{stage}", broken)
    args = argparse.Namespace(home=str(home), profile=None, json=False, verbose=False)
    assert _doctor(args) == 2
    output = capsys.readouterr()
    assert not output.out
    assert len(output.err.splitlines()) == 1
    assert "Traceback" not in output.err
